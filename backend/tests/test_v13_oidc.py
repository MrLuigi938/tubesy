"""Single sign-on against a small provider of our own."""
import base64
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from test_flow import ADMIN, login
from test_v13 import admin  # noqa: F401  (fixture)

CLIENT_ID, SECRET = "tubesy", "ein-langes-client-secret-mit-genug-zeichen"


class Provider:
    """Issues whatever the test wants – also wrong tokens."""

    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.alg, self.claims, self.override, self.userinfo = "RS256", {}, {}, None
        self.challenge = self.nonce = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, data, code=200):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.endswith("/.well-known/openid-configuration"):
                    return self.answer({
                        "issuer": outer.issuer, "authorization_endpoint": outer.base + "/authorize",
                        "token_endpoint": outer.base + "/token", "jwks_uri": outer.base + "/jwks",
                        "userinfo_endpoint": outer.base + "/userinfo", "scopes_supported": ["openid", "profile", "email"],
                    })
                if self.path == "/jwks":
                    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(outer.key.public_key()))
                    return self.answer({"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]})
                if self.path == "/userinfo":
                    return self.answer(outer.userinfo or {"sub": "?"})
                self.answer({}, 404)

            def do_POST(self):
                form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                basic = base64.b64decode(self.headers["Authorization"].removeprefix("Basic ")).decode()
                digest = hashlib.sha256(form["code_verifier"][0].encode()).digest()
                if basic != f"{CLIENT_ID}:{SECRET}" or base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != outer.challenge:
                    return self.answer({"error": "invalid_grant"}, 400)
                now = int(time.time())
                claims = {"iss": outer.issuer, "aud": CLIENT_ID, "iat": now, "exp": now + 300, "nonce": outer.nonce,
                          **outer.claims, **outer.override}
                key = SECRET if outer.alg == "HS256" else outer.key
                token = jwt.encode(claims, key, algorithm=outer.alg, headers={"kid": "k1"})
                self.answer({"access_token": "at", "token_type": "Bearer", "id_token": token})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.issuer = self.base + "/application/o/tubesy/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def idp():
    p = Provider()
    yield p
    p.server.shutdown()


@pytest.fixture
def service(admin, idp):  # noqa: F811
    r = admin.post("/api/admin/oidc", json={
        "name": "Authentik", "kind": "authentik", "issuer": idp.issuer + ".well-known/openid-configuration",
        "client_id": CLIENT_ID, "client_secret": SECRET, "auto_create": True, "admin_group": "tubesy-admins"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["slug"] == "authentik" and data["client_secret_set"] and SECRET not in r.text
    assert data["redirect_uri"].endswith("/api/auth/oidc/authentik/callback")
    yield data
    login(admin, ADMIN)
    admin.delete(f"/api/admin/oidc/{data['id']}")
    for u in admin.get("/api/admin/users").json():
        if u["username"].startswith("sso-"):
            admin.delete(f"/api/admin/users/{u['id']}")


@pytest.fixture
def browser(admin):  # noqa: F811
    from app.main import app

    return TestClient(app, headers={"X-Requested-With": "Tubesy"}, follow_redirects=False)


def start(browser, idp, path="/api/auth/oidc/authentik/login"):
    r = browser.get(path)
    assert r.status_code == 303, r.text
    return follow(idp, r.headers["location"])


def follow(idp, url):
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert q["code_challenge_method"] == "S256" and "openid" in q["scope"]
    idp.challenge, idp.nonce = q["code_challenge"], q["nonce"]
    return q


def come_back(browser, state, code="abc"):
    return browser.get(f"/api/auth/oidc/authentik/callback?code={code}&state={state}")


def sign_in(browser, idp, **claims):
    idp.claims = claims
    return come_back(browser, start(browser, idp)["state"])


def test_new_accounts_roles_and_groups(browser, idp, service, admin):  # noqa: F811
    status = browser.get("/api/status").json()
    assert status["providers"] == [{"slug": "authentik", "name": "Authentik", "kind": "authentik"}]

    r = sign_in(browser, idp, sub="u1", preferred_username="SSO-Anna", email="anna@example.org", groups=["leute"])
    assert r.headers["location"] == "/"
    me = browser.get("/api/auth/me").json()
    assert (me["username"], me["role"], me["has_password"]) == ("sso-anna", "user", False)
    # No password fits an account without one.
    assert browser.post("/api/auth/login", json={"username": "sso-anna", "password": "!"}).status_code == 401

    # Same person, new name at the provider, now in the admin group: same account.
    r = sign_in(browser, idp, sub="u1", preferred_username="anders", groups=["tubesy-admins"])
    me = browser.get("/api/auth/me").json()
    assert (me["username"], me["role"]) == ("sso-anna", "admin")
    sign_in(browser, idp, sub="u1", preferred_username="anders", groups=[])
    assert browser.get("/api/auth/me").json()["role"] == "user"

    # Groups that only the userinfo endpoint knows – and only for the same person.
    idp.userinfo = {"sub": "jemand-anders", "groups": ["tubesy-admins"]}
    sign_in(browser, idp, sub="u1", preferred_username="anders")
    assert browser.get("/api/auth/me").json()["role"] == "user"
    idp.userinfo = {"sub": "u1", "groups": ["tubesy-admins"]}
    sign_in(browser, idp, sub="u1", preferred_username="anders")
    assert browser.get("/api/auth/me").json()["role"] == "admin"

    # Restricted to a group.
    admin.put(f"/api/admin/oidc/{service['id']}", json={**service, "allowed_groups": "tubesy", "client_secret": None})
    browser.cookies.clear()
    r = sign_in(browser, idp, sub="u2", preferred_username="sso-bert", groups=["andere"])
    assert "Gruppe" in r.headers["location"] or "sso_error" in r.headers["location"]
    assert browser.get("/api/auth/me").status_code == 401
    # Blocked accounts stay out.
    uid = next(u["id"] for u in admin.get("/api/admin/users").json() if u["username"] == "sso-anna")
    admin.patch(f"/api/admin/users/{uid}", json={"is_active": False})
    r = sign_in(browser, idp, sub="u1", groups=["tubesy-admins"])
    assert "sso_error" in r.headers["location"] and browser.get("/api/auth/me").status_code == 401


def test_an_existing_account_is_never_taken_over(browser, idp, service, admin):  # noqa: F811
    admin.patch("/api/account", json={"email": "chef@example.org"})
    r = sign_in(browser, idp, sub="boese", preferred_username=ADMIN["username"], email="chef@example.org", email_verified=True)
    assert "sso_error" in r.headers["location"] and browser.get("/api/auth/me").status_code == 401

    # Its owner connects it after signing in with the password.
    login(browser, ADMIN)
    idp.claims = {"sub": "chef-sub", "preferred_username": "chef", "groups": ["tubesy-admins"]}
    q = follow(idp, browser.post("/api/account/oidc/authentik/link").json()["url"])
    assert come_back(browser, q["state"]).headers["location"] == "/account?sso=linked"
    assert browser.get("/api/account/oidc").json()[0]["linked"] is True
    browser.cookies.clear()
    sign_in(browser, idp, **idp.claims)
    assert browser.get("/api/auth/me").json()["username"] == ADMIN["username"]
    assert browser.delete("/api/account/oidc/authentik").status_code == 200


def test_attacks_on_the_sign_in(browser, idp, service):
    who = {"sub": "u9", "preferred_username": "sso-opfer"}
    # A state of another browser, a made-up one, and one used twice.
    state = start(browser, idp)["state"]
    cookies = dict(browser.cookies)
    browser.cookies.clear()
    assert "sso_error" in come_back(browser, state).headers["location"]
    assert "sso_error" in come_back(browser, "erfunden").headers["location"]
    browser.cookies.update(cookies)
    idp.claims = who
    assert come_back(browser, state).headers["location"] == "/"
    browser.cookies.clear()
    browser.cookies.update(cookies)
    assert "sso_error" in come_back(browser, state).headers["location"]
    browser.cookies.clear()

    for wrong in ({"nonce": "alt"}, {"aud": "andere-app"}, {"iss": "https://boese.example"}, {"exp": int(time.time()) - 600}):
        idp.override = wrong
        assert "sso_error" in sign_in(browser, idp, **who).headers["location"], wrong
        assert browser.get("/api/auth/me").status_code == 401
    idp.override = {}
    # Signed with a foreign key.
    right, idp.key = idp.key, rsa.generate_private_key(public_exponent=65537, key_size=2048)
    from app.services import oidc

    doc = oidc.discover(idp.issuer)
    oidc._keys[doc["jwks_uri"]] = (time.monotonic(), jwt.PyJWKSet.from_dict({"keys": [
        {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(right.public_key())), "kid": "k1", "use": "sig"}]}))
    assert "sso_error" in sign_in(browser, idp, **who).headers["location"]
    # Never to another site afterwards.
    for path in ("//boese.example", "https://boese.example", "/\\boese.example"):
        from app.routers.oidc import _safe_next

        assert _safe_next(path) == "/"


def test_authentik_without_a_signing_key(browser, idp, service):
    idp.alg = "HS256"
    assert sign_in(browser, idp, sub="u3", preferred_username="sso-carl").headers["location"] == "/"
    assert browser.get("/api/auth/me").json()["username"] == "sso-carl"
    # The only way in cannot be removed.
    assert browser.delete("/api/account/oidc/authentik").status_code == 409


def test_password_sign_in_can_be_switched_off(browser, service, admin):  # noqa: F811
    admin.post("/api/admin/users", json={"username": "sso-dora", "password": "dora-geheim-1"})
    admin.put("/api/admin/settings", json={"password_login": False})
    r = browser.post("/api/auth/login", json={"username": "sso-dora", "password": "dora-geheim-1"})
    assert r.status_code == 403
    assert browser.post("/api/auth/login", json=ADMIN).status_code == 200  # the emergency exit
    admin.put("/api/admin/settings", json={"password_login": True, "public_url": "https://tubesy.example/"})
    assert admin.get("/api/admin/oidc").json()["items"][0]["redirect_uri"].startswith("https://tubesy.example/api/")
    admin.put("/api/admin/settings", json={"public_url": ""})
    assert admin.post(f"/api/admin/oidc/{service['id']}/test").json()["missing_scopes"] == []
