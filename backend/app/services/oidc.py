"""Single sign-on with OpenID Connect (Authentik, Authelia, Keycloak, Pocket ID ...).

Authorization code flow with PKCE, state and nonce. The ID token is verified
(signature, issuer, audience, expiry, nonce) before anything in it is believed.

Accounts are connected by the provider's subject ("sub") only, never by e-mail
address or user name: both can often be chosen freely, at the provider or here,
and would let somebody take over a foreign account.
"""
import base64
import hashlib
import json
import logging
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

import jwt

from ..models import OidcProvider

log = logging.getLogger("tubesy.oidc")

TIMEOUT = 10
MAX_ANSWER = 1024 * 1024
DISCOVERY_TTL = 3600
PENDING_TTL = 600  # seconds to sign in at the provider
MAX_PENDING = 1000
WELL_KNOWN = "/.well-known/openid-configuration"
ASYMMETRIC = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]
SYMMETRIC = ["HS256", "HS384", "HS512"]  # Authentik without a signing key


class OidcError(Exception):
    """Something is wrong between Tubesy and the provider; the text is for people."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The answer decides who is signed in: it has to come from the address asked."""

    def redirect_request(self, *_args, **_kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _request(url: str, data: dict | None = None, headers: dict | None = None) -> dict:
    if not url.lower().startswith(("http://", "https://")):
        raise OidcError("Ungültige Adresse des Anmeldedienstes")
    req = urllib.request.Request(
        url, data=urllib.parse.urlencode(data).encode() if data is not None else None,
        headers={"Accept": "application/json", "User-Agent": "Tubesy", **(headers or {})},
    )
    try:
        with _opener.open(req, timeout=TIMEOUT) as resp:
            answer = json.loads(resp.read(MAX_ANSWER))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body = json.loads(exc.read(MAX_ANSWER))
            detail = str(body.get("error_description") or body.get("error") or "")
        except (ValueError, AttributeError):
            pass
        raise OidcError(f"Der Anmeldedienst antwortet mit Fehler {exc.code}{': ' + detail[:200] if detail else ''}")
    except ValueError:
        raise OidcError("Der Anmeldedienst antwortet nicht mit JSON – stimmt die Issuer-URL?")
    except OSError as exc:
        raise OidcError(f"Der Anmeldedienst ist nicht erreichbar: {getattr(exc, 'reason', exc)}")
    if not isinstance(answer, dict):
        raise OidcError("Unerwartete Antwort des Anmeldedienstes")
    return answer


def clean_issuer(value: str) -> str:
    """Accepts the issuer or the whole discovery address, as people copy either."""
    return value.strip().removesuffix(WELL_KNOWN)


_discovery: dict[str, tuple[float, dict]] = {}
_keys: dict[str, tuple[float, jwt.PyJWKSet]] = {}


def discover(issuer: str, fresh: bool = False) -> dict:
    """The provider's own description of its addresses (cached for an hour)."""
    now = time.monotonic()
    if not fresh and issuer in _discovery and now - _discovery[issuer][0] < DISCOVERY_TTL:
        return _discovery[issuer][1]
    doc = _request(issuer.rstrip("/") + WELL_KNOWN)
    # A document for another issuer could sign in anybody as anybody.
    if str(doc.get("issuer", "")).rstrip("/") != issuer.rstrip("/"):
        raise OidcError(f"Die Issuer-URL stimmt nicht: Der Dienst nennt sich {doc.get('issuer')}")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not str(doc.get(key, "")).lower().startswith(("http://", "https://")):
            raise OidcError(f"Im Discovery-Dokument des Anmeldedienstes fehlt {key}")
    _discovery[issuer] = (now, doc)
    return doc


def _signing_key(jwks_uri: str, token: str):
    kid = jwt.get_unverified_header(token).get("kid")

    def pick(key_set: jwt.PyJWKSet):
        keys = [k for k in key_set.keys if k.public_key_use in (None, "sig")]
        if kid is None:
            return keys[0] if len(keys) == 1 else None
        return next((k for k in keys if k.key_id == kid), None)

    cached = _keys.get(jwks_uri)
    if cached and time.monotonic() - cached[0] < DISCOVERY_TTL and (key := pick(cached[1])):
        return key
    # Unknown key: the provider may have changed its keys.
    key_set = jwt.PyJWKSet.from_dict(_request(jwks_uri))
    _keys[jwks_uri] = (time.monotonic(), key_set)
    key = pick(key_set)
    if key is None:
        raise OidcError("Der Schlüssel des Anmeldedienstes ist unbekannt")
    return key


# -- sign-ins in progress --------------------------------------------------------

@dataclass
class Pending:
    provider_id: int
    nonce: str
    verifier: str
    redirect_uri: str
    remember: bool
    next: str
    link_user_id: int | None  # set: connect the account of this signed-in user
    expires: float


_pending: dict[str, Pending] = {}


def begin(provider: OidcProvider, redirect_uri: str, remember: bool, next_path: str, link_user_id: int | None = None) -> tuple[str, str]:
    """Returns (address to send the browser to, state)."""
    doc = discover(provider.issuer)
    now = time.monotonic()
    for key in [k for k, p in list(_pending.items()) if p.expires < now]:
        _pending.pop(key, None)
    if len(_pending) >= MAX_PENDING:
        _pending.pop(next(iter(_pending)), None)
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    _pending[state] = Pending(provider.id, nonce, verifier, redirect_uri, remember, next_path, link_user_id, now + PENDING_TTL)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urllib.parse.urlencode({
        "response_type": "code", "client_id": provider.client_id, "redirect_uri": redirect_uri,
        "scope": provider.scopes, "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    endpoint = doc["authorization_endpoint"]
    return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}", state


def take(state: str) -> Pending | None:
    """The sign-in that belongs to a state; every state works only once."""
    p = _pending.pop(state, None)
    return p if p is not None and p.expires >= time.monotonic() else None


def finish(provider: OidcProvider, pending: Pending, code: str) -> dict:
    """Exchanges the code and returns the verified claims about the person."""
    doc = discover(provider.issuer)
    data = {
        "grant_type": "authorization_code", "code": code, "redirect_uri": pending.redirect_uri,
        "code_verifier": pending.verifier,
    }
    headers = {}
    methods = doc.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    if provider.client_secret and "client_secret_basic" in methods:
        pair = f"{urllib.parse.quote(provider.client_id, safe='')}:{urllib.parse.quote(provider.client_secret, safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    else:
        data["client_id"] = provider.client_id
        if provider.client_secret:
            data["client_secret"] = provider.client_secret
    answer = _request(doc["token_endpoint"], data, headers)
    token = answer.get("id_token")
    if not token:
        raise OidcError("Der Anmeldedienst hat kein ID-Token geschickt (Scope openid?)")
    claims = verify(provider, doc, token, pending.nonce)

    # Some providers put names and groups only into the userinfo answer.
    missing = not (claims.get("preferred_username") or claims.get("email")) or provider.groups_claim not in claims
    if missing and answer.get("access_token") and doc.get("userinfo_endpoint"):
        try:
            info = _request(doc["userinfo_endpoint"], headers={"Authorization": f"Bearer {answer['access_token']}"})
        except OidcError as exc:
            log.warning("Userinfo von %s: %s", provider.name, exc)
        else:
            if info.get("sub") == claims["sub"]:
                claims = {**info, **claims}
    return claims


def verify(provider: OidcProvider, doc: dict, token: str, nonce: str) -> dict:
    try:
        alg = jwt.get_unverified_header(token).get("alg")
        if alg in SYMMETRIC:
            if not provider.client_secret:
                raise OidcError("Das ID-Token ist mit dem Client-Secret signiert, es ist aber keines hinterlegt")
            key, algorithms = provider.client_secret, SYMMETRIC
        else:
            key, algorithms = _signing_key(doc["jwks_uri"], token).key, ASYMMETRIC
        claims = jwt.decode(
            token, key, algorithms=algorithms, audience=provider.client_id, issuer=doc["issuer"], leeway=60,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise OidcError(f"Das ID-Token ist ungültig: {exc}")
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise OidcError("Das ID-Token gehört nicht zu dieser Anmeldung")
    if isinstance(claims["aud"], list) and len(claims["aud"]) > 1 and claims.get("azp") != provider.client_id:
        raise OidcError("Das ID-Token ist für eine andere Anwendung")
    if not str(claims["sub"]).strip():
        raise OidcError("Das ID-Token nennt kein Konto")
    return claims


def groups_of(provider: OidcProvider, claims: dict) -> set[str]:
    value = claims.get(provider.groups_claim)
    if isinstance(value, str):
        value = [value]
    return {str(g).strip().lstrip("/") for g in value} if isinstance(value, list) else set()


def wanted_groups(text: str) -> set[str]:
    return {g.strip().lstrip("/") for g in (text or "").split(",") if g.strip()}
