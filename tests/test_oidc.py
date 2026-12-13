"""OpenID Connect sign-in against a stand-in provider with a real signing key."""
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from conftest import Client, numbers
from cryptography.hazmat.primitives.asymmetric import rsa

from hivescale.config import get_settings
from hivescale.models import User
from hivescale.routers import auth

ISSUER = "https://id.example"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def provider(monkeypatch):
    s = get_settings().model_copy(update={"auth_mode": "oidc", "oidc_issuer": ISSUER, "oidc_client_id": "hive", "oidc_client_secret": "s"})
    monkeypatch.setattr(auth, "get_settings", lambda: s)
    answer = {"key": KEY, "claims": {}}

    def get(url, **_):
        doc = {"issuer": ISSUER, "authorization_endpoint": ISSUER + "/auth", "token_endpoint": ISSUER + "/token", "jwks_uri": ISSUER + "/keys"}
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key())) | {"kid": "k1", "alg": "RS256", "use": "sig"}
        return httpx.Response(200, json=doc if "well-known" in url else {"keys": [jwk]}, request=httpx.Request("GET", url))

    def post(url, data, **_):
        assert data["code_verifier"] and data["client_secret"] == "s"
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": "hive", "iat": now, "exp": now + 60, "email_verified": True, **answer["claims"]}
        token = jwt.encode(claims, answer["key"], algorithm="RS256", headers={"kid": "k1"})
        return httpx.Response(200, json={"id_token": token}, request=httpx.Request("POST", url))

    monkeypatch.setattr(auth.httpx, "get", get)
    monkeypatch.setattr(auth.httpx, "post", post)
    return answer


def sign_in(app, provider, tamper_state=False, **claims):
    c = Client(app, follow_redirects=False)
    sent = parse_qs(urlparse(c.get("/api/auth/oidc/start").headers["location"]).query)
    provider["claims"] = {"nonce": sent["nonce"][0], **claims}
    r = c.get("/api/auth/oidc/callback", params={"code": "x", "state": "bad" if tamper_state else sent["state"][0]})
    return c, r.status_code


def test_invited_person_is_linked_by_verified_email(app, db, provider):
    email = f"keeper{next(numbers)}@farm.example"
    db.add(User(email=email, display_name="Keeper"))
    db.commit()
    assert sign_in(app, provider, sub="1", email=email, email_verified=False)[1] == 403
    c, code = sign_in(app, provider, sub="1", email=email)
    assert code == 302 and c.get("/api/me").json()["email"] == email
    assert sign_in(app, provider, sub="2", email=email)[1] == 403  # someone else with the same address
    assert sign_in(app, provider, sub="1", email="changed@farm.example")[1] == 302  # the subject stays linked


def test_strangers_and_forgeries_are_refused(app, db, provider):
    email = f"owner{next(numbers)}@farm.example"
    db.add(User(email=email, display_name="Owner"))
    db.commit()
    assert sign_in(app, provider, sub="9", email="stranger@farm.example")[1] == 403
    assert sign_in(app, provider, tamper_state=True, sub="9", email=email)[1] == 400
    assert sign_in(app, provider, sub="9", email=email, nonce="other")[1] == 401
    assert sign_in(app, provider, sub="9", email=email, aud="someone-else")[1] == 401
    assert sign_in(app, provider, sub="9", email=email, exp=int(time.time()) - 600)[1] == 401
    provider["key"] = OTHER
    assert sign_in(app, provider, sub="9", email=email)[1] == 401


def test_local_password_is_off_when_oidc_is_on(app, provider):
    assert Client(app).post("/api/auth/login", json={"email": "a@b.example", "password": "x"}).status_code == 404
