"""Alert handling and organization members."""
import secrets

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select

from ..config import get_settings

from ..db import utcnow
from ..deps import Auth, Db, problem
from ..models import ROLES, Alert, Hive, Membership, MembershipApiary, User, UserSession
from ..security import hash_password
from ..services.audit import audit
from ..views import alert_json, user_names

router = APIRouter(prefix="/api")

OUTCOMES = ("swarm_observed", "harvest", "equipment_change", "disturbance", "scale_fault", "food_shortage",
            "no_issue_found", "other")


@router.get("/orgs/{org_id}/alerts")
def list_alerts(org_id: str, access: Auth, db: Db, resolved: bool = False):
    allowed = {a.id: a.timezone for a in access.apiaries(org_id)}
    q = select(Alert, Hive.name, Hive.apiary_id).join(Hive, Hive.id == Alert.hive_id).where(Alert.org_id == org_id, Hive.apiary_id.in_(list(allowed)))
    if not resolved:
        q = q.where(Alert.resolved_at.is_(None))
    rows = db.execute(q.order_by(Alert.resolved_at.is_not(None), Alert.first_seen.desc()).limit(200)).all()
    names = user_names(db, [a.acknowledged_by for a, *_ in rows])
    return [alert_json(a, name, names, allowed[apiary]) for a, name, apiary in rows]


def _alert(db, access, alert_id) -> Alert:
    alert = db.get(Alert, alert_id)
    if not alert:
        raise HTTPException(404, "Not found")
    access.hive(alert.hive_id, "log")
    return alert


@router.post("/alerts/{alert_id}/ack")
def ack_alert(alert_id: str, access: Auth, db: Db):
    alert = _alert(db, access, alert_id)
    if not alert.acknowledged_at:
        alert.acknowledged_at, alert.acknowledged_by = utcnow(), access.user.id
        audit(db, alert.org_id, access.user.id, "alert.acknowledged", alert.id)
        db.commit()
    return alert_json(alert, names=user_names(db, [alert.acknowledged_by]))


class Outcome(BaseModel):
    outcome: str
    note: str | None = Field(None, max_length=2000)

    @field_validator("outcome")
    @classmethod
    def known(cls, v):
        if v not in OUTCOMES:
            raise ValueError("Unknown outcome")
        return v


@router.post("/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: str, body: Outcome, access: Auth, db: Db):
    """Stores what the beekeeper found, apart from the measured evidence."""
    alert = _alert(db, access, alert_id)
    now = utcnow()
    alert.outcome, alert.outcome_note = body.outcome, body.note
    if not alert.acknowledged_at:
        alert.acknowledged_at, alert.acknowledged_by = now, access.user.id
    if not alert.resolved_at:
        alert.resolved_at, alert.resolution = now, "beekeeper"
    audit(db, alert.org_id, access.user.id, "alert.resolved", alert.id, outcome=body.outcome)
    db.commit()
    return alert_json(alert, names=user_names(db, [alert.acknowledged_by]))


class MemberIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    display_name: str = Field(min_length=1, max_length=80)
    role: str
    all_apiaries: bool = True
    apiary_ids: list[str] = []
    can_view_location: bool = False

    @field_validator("role")
    @classmethod
    def known(cls, v):
        if v not in ROLES:
            raise ValueError("Unknown role")
        return v


def _member_json(db, m: Membership, u: User):
    scope = db.scalars(select(MembershipApiary.apiary_id).where(MembershipApiary.membership_id == m.id)).all()
    return {"id": m.id, "email": u.email, "name": u.display_name, "role": m.role, "all_apiaries": m.all_apiaries,
            "apiary_ids": list(scope), "can_view_location": m.can_view_location or m.role == "owner"}


def _last_owner(db, m: Membership) -> bool:
    owners = db.scalars(select(Membership.id).where(Membership.org_id == m.org_id, Membership.role == "owner")
                        .with_for_update()).all()
    return owners == [m.id]


@router.get("/orgs/{org_id}/members")
def members(org_id: str, access: Auth, db: Db):
    access.org(org_id, "manage")
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                      .where(Membership.org_id == org_id).order_by(User.display_name)).all()
    return [_member_json(db, m, u) for m, u in rows]


@router.put("/orgs/{org_id}/members")
def save_member(org_id: str, body: MemberIn, access: Auth, db: Db):
    """Invite or change a member. An invited person signs in with the same verified email address."""
    access.org(org_id, "manage")
    if not set(body.apiary_ids) <= {a.id for a in access.apiaries(org_id)}:
        raise HTTPException(404, "Not found")
    email = body.email.lower()
    user, temporary = db.scalar(select(User).where(User.email == email)), None
    if not user:
        user = User(email=email, display_name=body.display_name)
        if get_settings().passwords:  # shown once to the owner, who hands it over
            temporary = secrets.token_urlsafe(12)
            user.password_hash = hash_password(temporary)
        db.add(user)
        db.flush()
    m = db.scalar(select(Membership).where(Membership.org_id == org_id, Membership.user_id == user.id))
    if not m:
        m = Membership(org_id=org_id, user_id=user.id, role=body.role)
        db.add(m)
    elif body.role != "owner" and _last_owner(db, m):
        raise problem(409, "last_owner", "An organization needs at least one owner.")
    m.role, m.all_apiaries, m.can_view_location = body.role, body.all_apiaries, body.can_view_location
    db.flush()
    db.execute(delete(MembershipApiary).where(MembershipApiary.membership_id == m.id))
    if not body.all_apiaries:
        db.add_all(MembershipApiary(membership_id=m.id, apiary_id=a) for a in set(body.apiary_ids))
    audit(db, org_id, access.user.id, "member.saved", user.id, role=body.role, all_apiaries=body.all_apiaries)
    db.commit()
    return _member_json(db, m, user) | ({"temporary_password": temporary} if temporary else {})


@router.post("/orgs/{org_id}/members/{member_id}/password")
def reset_password(org_id: str, member_id: str, access: Auth, db: Db):
    """A new temporary password for a forgotten one. Only for people in no other organization, so that one owner
    can never take over an account another organization depends on."""
    access.org(org_id, "manage")
    m = db.get(Membership, member_id)
    if not get_settings().passwords or not m or m.org_id != org_id:
        raise HTTPException(404, "Not found")
    if db.scalar(select(func.count()).select_from(Membership).where(Membership.user_id == m.user_id)) > 1:
        raise problem(409, "other_organization", "This person also belongs to another organization and must ask there.")
    user, temporary = db.get(User, m.user_id), secrets.token_urlsafe(12)
    user.password_hash = hash_password(temporary)
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    audit(db, org_id, access.user.id, "password.reset", user.id)
    db.commit()
    return {"temporary_password": temporary}


@router.delete("/orgs/{org_id}/members/{member_id}")
def remove_member(org_id: str, member_id: str, access: Auth, db: Db):
    access.org(org_id, "manage")
    m = db.get(Membership, member_id)
    if not m or m.org_id != org_id:
        raise HTTPException(404, "Not found")
    if _last_owner(db, m):
        raise problem(409, "last_owner", "An organization needs at least one owner.")
    audit(db, org_id, access.user.id, "member.removed", m.user_id)
    db.delete(m)
    db.commit()
    return {"ok": True}
