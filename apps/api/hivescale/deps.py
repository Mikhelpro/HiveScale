from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .db import get_db, utcnow
from .models import User, UserSession
from .security import same, sha256
from .services.access import Access

COOKIE = "hs_session"
Db = Annotated[Session, Depends(get_db)]


def problem(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


def current_session(request: Request, db: Db) -> UserSession:
    token = request.cookies.get(COOKIE)
    row = db.get(UserSession, sha256(token)) if token else None
    if not row or row.expires_at <= utcnow():
        raise HTTPException(401, "Please sign in.")
    if request.method not in ("GET", "HEAD") and not same(request.headers.get("x-csrf-token", ""), row.csrf_token):
        raise HTTPException(403, "This page is out of date. Reload and try again.")
    return row


def current_access(db: Db, session: Annotated[UserSession, Depends(current_session)]) -> Access:
    user = db.get(User, session.user_id)
    if not user or user.disabled:
        raise HTTPException(401, "Please sign in.")
    return Access(db, user)


Session_ = Annotated[UserSession, Depends(current_session)]
Auth = Annotated[Access, Depends(current_access)]
