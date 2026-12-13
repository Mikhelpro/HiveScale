"""Server-side authorization. Objects outside the caller's scope look exactly like missing ones."""
from fastapi import HTTPException
from sqlalchemy import select

from ..models import Apiary, Device, Hive, Installation, Membership, MembershipApiary, User

PERMISSIONS = {
    "read": {"viewer", "beekeeper", "technician", "owner"},
    "log": {"beekeeper", "technician", "owner"},       # interventions, alert handling
    "commission": {"technician", "owner"},             # claims, hives, tare, moves
    "manage": {"owner"},                               # members, release, apiary settings
}
NOT_FOUND = "Not found"


class Access:
    def __init__(self, db, user: User):
        self.db, self.user = db, user
        self.memberships = {m.org_id: m for m in db.scalars(select(Membership).where(Membership.user_id == user.id))}
        self._scopes: dict[str, set[str]] = {}

    def allowed(self, org_id: str, permission: str) -> bool:
        m = self.memberships.get(org_id)
        return bool(m) and m.role in PERMISSIONS[permission]

    def org(self, org_id: str, permission="read") -> Membership:
        m = self.memberships.get(org_id)
        if not m:
            raise HTTPException(404, NOT_FOUND)
        if m.role not in PERMISSIONS[permission]:
            raise HTTPException(403, f"Your role ({m.role}) does not allow this action.")
        return m

    def sees_apiary(self, apiary: Apiary) -> bool:
        m = self.memberships.get(apiary.org_id)
        if not m:
            return False
        if m.role == "owner" or m.all_apiaries:
            return True
        if m.id not in self._scopes:
            self._scopes[m.id] = set(self.db.scalars(
                select(MembershipApiary.apiary_id).where(MembershipApiary.membership_id == m.id)))
        return apiary.id in self._scopes[m.id]

    def apiary(self, apiary_id: str, permission="read") -> Apiary:
        apiary = self.db.get(Apiary, apiary_id)
        if not apiary or not self.sees_apiary(apiary):
            raise HTTPException(404, NOT_FOUND)
        self.org(apiary.org_id, permission)
        return apiary

    def hive(self, hive_id: str, permission="read") -> tuple[Hive, Apiary]:
        hive = self.db.get(Hive, hive_id)
        if not hive:
            raise HTTPException(404, NOT_FOUND)
        return hive, self.apiary(hive.apiary_id, permission)

    def apiaries(self, org_id: str) -> list[Apiary]:
        self.org(org_id)
        rows = self.db.scalars(select(Apiary).where(Apiary.org_id == org_id).order_by(Apiary.name))
        return [a for a in rows if self.sees_apiary(a)]

    def installed(self, device_id: str, permission="read") -> tuple[Device, Installation, Hive, Apiary]:
        """A device that is currently installed on a hive the caller can reach."""
        device = self.db.get(Device, device_id)
        if not device or not device.org_id or device.org_id not in self.memberships:
            raise HTTPException(404, NOT_FOUND)
        inst = self.db.scalar(select(Installation).where(Installation.device_id == device_id,
                                                         Installation.org_id == device.org_id,
                                                         Installation.ended_at.is_(None)))
        if not inst:
            self.org(device.org_id, "manage")  # an owner may still see an uninstalled scale
            raise HTTPException(409, "This scale is not installed on a hive.")
        hive, apiary = self.hive(inst.hive_id, permission)
        return device, inst, hive, apiary

    def can_locate(self, org_id: str) -> bool:
        m = self.memberships.get(org_id)
        return bool(m) and (m.role == "owner" or m.can_view_location)
