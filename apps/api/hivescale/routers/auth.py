"""Sign-in: email and password (the prototype), or an OpenID Connect provider."""
import base64
import hashlib
import json
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from ..config import get_settings
from ..db import utcnow
from ..deps import COOKIE, Auth, Db, Session_
from ..models import Organization, User, UserSession
from ..security import check_password, hash_password, same, sha256
from ..services.audit import audit

router = APIRouter(prefix="/api")
OIDC_COOKIE = "hs_oidc"


class RateLimit:
    """Per-process sliding window. Put a shared limiter in front before running several API instances."""

    def __init__(self, limit: int, seconds: int):
        self.limit, self.seconds, self.hits = limit, seconds, defaultdict(deque)

    def check(self, key: str):
        q = self.hits[key]
        while q and q[0] < time.monotonic() - self.seconds:
            q.popleft()
        if len(q) >= self.limit:
            raise HTTPException(429, "Too many attempts. Wait a few minutes and try again.")

    def hit(self, key: str):
        if len(self.hits) > 10_000:
            self.hits.clear()
        self.hits[key].append(time.monotonic())


logins = RateLimit(8, 600)


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


def start_session(db, response: Response, user: User):
    s = get_settings()
    db.execute(delete(UserSession).where(UserSession.expires_at < utcnow()))
    token = secrets.token_urlsafe(32)
    db.add(UserSession(token_hash=sha256(token), user_id=user.id, csrf_token=secrets.token_urlsafe(24),
                       expires_at=utcnow() + timedelta(hours=s.session_hours)))
    audit(db, None, user.id, "session.started", user.id)
    db.commit()
    response.set_cookie(COOKIE, token, max_age=s.session_hours * 3600, httponly=True, samesite="lax",
                        secure=s.production, path="/")


@router.get("/auth/mode")
def mode():
    return {"mode": "local" if get_settings().passwords else "oidc"}


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response, db: Db):
    if not get_settings().passwords:
        raise HTTPException(404, "Not found")
    email = body.email.strip().lower()
    key = f"{request.client.host if request.client else ''}|{email}"
    logins.check(key)
    user = db.scalar(select(User).where(User.email == email))
    if not check_password(user.password_hash if user and not user.disabled else None, body.password):
        logins.hit(key)
        raise HTTPException(401, "Email or password is not correct.")
    start_session(db, response, user)
    return {"ok": True}


class NewPassword(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(min_length=12, max_length=200)


@router.post("/auth/password")
def change_password(body: NewPassword, request: Request, access: Auth, session: Session_, db: Db):
    """Own password only. Every other session of this person ends."""
    if not get_settings().passwords:
        raise HTTPException(404, "Not found")
    key = f"{request.client.host if request.client else ''}|{access.user.email}"
    logins.check(key)
    if not check_password(access.user.password_hash, body.current):
        logins.hit(key)
        raise HTTPException(401, "The current password is not correct.")
    access.user.password_hash = hash_password(body.new)
    db.execute(delete(UserSession).where(UserSession.user_id == access.user.id, UserSession.token_hash != session.token_hash))
    audit(db, None, access.user.id, "password.changed", access.user.id)
    db.commit()
    return {"ok": True}


@router.post("/auth/logout")
def logout(session: Session_, response: Response, db: Db):
    db.delete(session)
    db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(access: Auth, session: Session_, db: Db):
    orgs = {o.id: o for o in db.scalars(select(Organization).where(Organization.id.in_(access.memberships)))}
    members = sorted(access.memberships.values(), key=lambda m: orgs[m.org_id].name)
    return {"id": access.user.id, "email": access.user.email, "name": access.user.display_name, "csrf": session.csrf_token,
            "organizations": [{"id": m.org_id, "name": orgs[m.org_id].name, "synthetic": orgs[m.org_id].synthetic,
                               "role": m.role, "can_view_location": access.can_locate(m.org_id)} for m in members]}


# --- OpenID Connect, authorization code with PKCE -------------------------------------------------------

def _discover():
    issuer = get_settings().oidc_issuer.rstrip("/")
    doc = httpx.get(issuer + "/.well-known/openid-configuration", timeout=10).raise_for_status().json()
    if doc["issuer"].rstrip("/") != issuer:
        raise HTTPException(502, "Sign-in provider is misconfigured.")
    return doc


def _redirect_uri():
    return get_settings().public_url.rstrip("/") + "/api/auth/oidc/callback"


@router.get("/auth/oidc/start")
def oidc_start():
    s = get_settings()
    if s.auth_mode != "oidc":
        raise HTTPException(404, "Not found")
    doc = _discover()
    flow = {k: secrets.token_urlsafe(32) for k in ("state", "nonce", "verifier")}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(flow["verifier"].encode()).digest()).rstrip(b"=").decode()
    query = urlencode({"response_type": "code", "client_id": s.oidc_client_id, "redirect_uri": _redirect_uri(),
                       "scope": "openid email profile", "state": flow["state"], "nonce": flow["nonce"],
                       "code_challenge": challenge, "code_challenge_method": "S256"})
    response = RedirectResponse(f"{doc['authorization_endpoint']}?{query}", 302)
    response.set_cookie(OIDC_COOKIE, base64.urlsafe_b64encode(json.dumps(flow).encode()).decode(), max_age=600,
                        httponly=True, samesite="lax", secure=s.production, path="/api/auth")
    return response


@router.get("/auth/oidc/callback")
def oidc_callback(request: Request, db: Db, code: str = "", state: str = ""):
    s = get_settings()
    if s.auth_mode != "oidc":
        raise HTTPException(404, "Not found")
    try:
        flow = json.loads(base64.urlsafe_b64decode(request.cookies.get(OIDC_COOKIE, "")))
    except ValueError:
        raise HTTPException(400, "Sign-in expired. Start again.")
    if not code or not same(state, flow["state"]):
        raise HTTPException(400, "Sign-in could not be verified. Start again.")
    doc = _discover()
    token = httpx.post(doc["token_endpoint"], timeout=10, data={
        "grant_type": "authorization_code", "code": code, "redirect_uri": _redirect_uri(), "client_id": s.oidc_client_id,
        "client_secret": s.oidc_client_secret, "code_verifier": flow["verifier"]})
    if token.status_code != 200:
        raise HTTPException(401, "The sign-in provider rejected this attempt.")
    try:
        id_token = token.json()["id_token"]
        jwks = jwt.PyJWKSet.from_dict(httpx.get(doc["jwks_uri"], timeout=10).raise_for_status().json())
        key = jwks[jwt.get_unverified_header(id_token)["kid"]]
        claims = jwt.decode(id_token, key.key, algorithms=["RS256", "ES256"], audience=s.oidc_client_id,
                            issuer=doc["issuer"], options={"require": ["exp", "iat", "sub", "aud", "iss"]})
    except (jwt.PyJWTError, KeyError):
        raise HTTPException(401, "The sign-in response was not valid.")
    if not same(str(claims.get("nonce", "")), flow["nonce"]):
        raise HTTPException(401, "The sign-in response was not valid.")
    user = db.scalar(select(User).where(User.oidc_issuer == claims["iss"], User.oidc_subject == claims["sub"]))
    if not user and claims.get("email_verified") is True and claims.get("email"):
        # First sign-in of an invited person. An account already linked elsewhere is never taken over.
        user = db.scalar(select(User).where(User.email == claims["email"].lower(), User.oidc_subject.is_(None)))
        if user:
            user.oidc_issuer, user.oidc_subject = claims["iss"], claims["sub"]
    if not user or user.disabled:
        raise HTTPException(403, "This account has not been invited. Ask your organization owner for access.")
    response = RedirectResponse("/", 302)
    start_session(db, response, user)
    response.delete_cookie(OIDC_COOKIE, path="/api/auth")
    return response
