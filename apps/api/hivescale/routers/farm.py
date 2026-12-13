"""Apiaries, hives, history and the activity log."""
from datetime import datetime, timedelta, timezone
from statistics import median_low
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..db import utcnow
from ..deps import Auth, Db, problem
from ..models import (Alert, Apiary, Colony, DailySummary, Device, Hive, Installation, Intervention, MembershipApiary,
                      Reading, Tare, User)
from ..services.audit import audit
from ..services.daily import local_day, mark_dirty
from ..services.weights import EquipmentTimeline, effective_at
from ..views import alert_json, apiary_json, day_json, device_json, event_json, reading_json, tare_json, user_names

router = APIRouter(prefix="/api")


# --- apiaries ------------------------------------------------------------------------------------------

class ApiaryIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    timezone: str = Field("", validate_default=True)
    latitude: float | None = Field(None, ge=-90, le=90)
    longitude: float | None = Field(None, ge=-180, le=180)
    location_source: str | None = Field(None, pattern="^(gps|manual)$")
    baseline_start: str = Field("04:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    baseline_minutes: int = Field(30, ge=20, le=120)

    @field_validator("timezone")
    @classmethod
    def zone(cls, v):
        v = v or get_settings().default_timezone
        try:
            ZoneInfo(v)
        except Exception:
            raise ValueError("Unknown time zone")
        return v

    @model_validator(mode="after")
    def both(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Give both latitude and longitude, or neither")
        return self


@router.get("/orgs/{org_id}/apiaries")
def list_apiaries(org_id: str, access: Auth):
    return [apiary_json(a, access) for a in access.apiaries(org_id)]


@router.post("/orgs/{org_id}/apiaries", status_code=201)
def create_apiary(org_id: str, body: ApiaryIn, access: Auth, db: Db):
    m = access.org(org_id, "commission")
    apiary = Apiary(org_id=org_id, **body.model_dump())
    db.add(apiary)
    db.flush()
    if not m.all_apiaries and m.role != "owner":
        db.add(MembershipApiary(membership_id=m.id, apiary_id=apiary.id))
    audit(db, org_id, access.user.id, "apiary.created", apiary.id)
    db.commit()
    return apiary_json(apiary, access)


@router.put("/apiaries/{apiary_id}")
def update_apiary(apiary_id: str, body: ApiaryIn, access: Auth, db: Db):
    apiary = access.apiary(apiary_id, "manage")
    for k, v in body.model_dump().items():
        setattr(apiary, k, v)
    audit(db, apiary.org_id, access.user.id, "apiary.updated", apiary.id)
    db.commit()
    return apiary_json(apiary, access)


class HiveIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.post("/apiaries/{apiary_id}/hives", status_code=201)
def create_hive(apiary_id: str, body: HiveIn, access: Auth, db: Db):
    apiary = access.apiary(apiary_id, "commission")
    hive = Hive(org_id=apiary.org_id, apiary_id=apiary.id, name=body.name.strip())
    db.add(hive)
    try:
        db.flush()
    except IntegrityError:
        raise problem(409, "name_taken", "This apiary already has a hive with that name.")
    audit(db, apiary.org_id, access.user.id, "hive.created", hive.id)
    db.commit()
    return {"id": hive.id, "name": hive.name, "apiary_id": apiary.id}


@router.get("/apiaries/{apiary_id}/hives")
def apiary_hives(apiary_id: str, access: Auth, db: Db):
    return _overview(db, [access.apiary(apiary_id)], access)["hives"]


@router.get("/orgs/{org_id}/overview")
def overview(org_id: str, access: Auth, db: Db):
    return _overview(db, access.apiaries(org_id), access)


# --- hive state ----------------------------------------------------------------------------------------

def latest(db, inst: Installation, valid=False) -> Reading | None:
    q = select(Reading).where(Reading.installation_id == inst.id, Reading.observed_at.is_not(None))
    if valid:
        q = q.where(Reading.gross_g.is_not(None))
    return db.scalars(q.order_by(Reading.observed_at.desc(), Reading.id.desc()).limit(1)).first()


def hive_state(db, inst: Installation | None, device: Device | None, colony: Colony | None, now: datetime) -> dict:
    out = {"colony": colony and {"id": colony.id, "label": colony.label, "started_at": colony.started_at},
           "installation": None, "device": None, "last_valid": None, "last_reading": None, "state": "no_scale",
           "empty_equipment_g": None, "change_since_start_g": None}
    if not inst:
        return out
    newest, good = latest(db, inst), latest(db, inst, valid=True)
    timeline = EquipmentTimeline(db, inst)
    if good:
        out["last_valid"] = reading_json(good, timeline.net_g(good))
        out["empty_equipment_g"] = timeline.empty_g(good.tare_version, good.observed_at)
        if inst.start_reference_g is not None:
            out["change_since_start_g"] = good.gross_g - inst.start_reference_g
    if newest:
        out["last_reading"] = reading_json(newest, timeline.net_g(newest))
    out["installation"] = {"id": inst.id, "started_at": inst.started_at, "change_only": inst.change_only,
                           "start_reference_g": inst.start_reference_g, "start_reference_at": inst.start_reference_at}
    out["device"] = device_json(device, now)
    if not newest and not device.last_contact_at:
        out["state"] = "waiting"
    elif not out["device"]["connected"]:
        out["state"] = "offline"
    elif not newest:
        out["state"] = "waiting"
    elif newest.gross_g is None:
        out["state"] = "sensor_error"
    else:
        out["state"] = "no_measurements" if now - newest.observed_at > timedelta(minutes=5) else "ok"
    return out


def _overview(db, apiaries: list[Apiary], access) -> dict:
    now = utcnow()
    by_id = {a.id: a for a in apiaries}
    hives = db.scalars(select(Hive).where(Hive.apiary_id.in_(by_id)).order_by(Hive.name)).all()
    ids = [h.id for h in hives]
    installs = {i.hive_id: i for i in db.scalars(select(Installation).where(Installation.hive_id.in_(ids),
                                                                            Installation.ended_at.is_(None)))}
    devices = {d.id: d for d in db.scalars(select(Device).where(Device.id.in_([i.device_id for i in installs.values()])))}
    colonies = {c.hive_id: c for c in db.scalars(select(Colony).where(Colony.hive_id.in_(ids), Colony.ended_at.is_(None)))}
    alerts: dict[str, list] = {}
    for a in db.scalars(select(Alert).where(Alert.hive_id.in_(ids), Alert.resolved_at.is_(None)).order_by(Alert.first_seen.desc())):
        alerts.setdefault(a.hive_id, []).append(alert_json(a))
    days: dict[str, list] = {}
    for d in db.scalars(select(DailySummary).where(
            DailySummary.hive_id.in_(ids), DailySummary.local_date >= (now - timedelta(days=8)).date(),
            DailySummary.status != "window_open").order_by(DailySummary.local_date)):
        days.setdefault(d.installation_id, []).append(d)
    out = []
    for h in hives:
        inst = installs.get(h.id)
        daily = days.get(inst.id, []) if inst else []
        out.append({"id": h.id, "name": h.name, "apiary_id": h.apiary_id, "apiary_name": by_id[h.apiary_id].name,
                    "timezone": by_id[h.apiary_id].timezone, "alerts": alerts.get(h.id, []),
                    "latest_day": day_json(daily[-1]) if daily else None,
                    "trend": [{"date": d.local_date, "baseline_g": d.baseline_g} for d in daily[-7:]],
                    **hive_state(db, inst, devices.get(inst.device_id) if inst else None, colonies.get(h.id), now)})
    rank = {"critical": 0, "warning": 1, "info": 2}
    out.sort(key=lambda h: (min((rank[a["severity"]] for a in h["alerts"]), default=3), h["apiary_name"], h["name"]))
    return {"now": now, "apiaries": [apiary_json(a, access) for a in apiaries], "hives": out}


@router.get("/hives/{hive_id}")
def hive_detail(hive_id: str, access: Auth, db: Db):
    hive, apiary = access.hive(hive_id)
    now = utcnow()
    inst = db.scalar(select(Installation).where(Installation.hive_id == hive.id, Installation.ended_at.is_(None)))
    colony = db.scalar(select(Colony).where(Colony.hive_id == hive.id, Colony.ended_at.is_(None)))
    alerts = db.scalars(select(Alert).where(Alert.hive_id == hive.id)
                        .order_by(Alert.resolved_at.is_not(None), Alert.first_seen.desc()).limit(20)).all()
    names = user_names(db, [a.acknowledged_by for a in alerts])
    return {"id": hive.id, "name": hive.name, "now": now, "apiary": apiary_json(apiary, access),
            "role": access.memberships[hive.org_id].role, "alerts": [alert_json(a, hive.name, names) for a in alerts],
            **hive_state(db, inst, db.get(Device, inst.device_id) if inst else None, colony, now)}


RANGES = {"24h": (timedelta(hours=24), 300), "7d": (timedelta(days=7), 1800), "30d": (timedelta(days=30), 7200)}


@router.get("/hives/{hive_id}/series")
def series(hive_id: str, access: Auth, db: Db, range: str = Query("24h", pattern="^(24h|7d|30d)$")):
    """Each point is one real stored reading: the one with the median gross of its time bucket."""
    hive, _ = access.hive(hive_id)
    span, step = RANGES[range]
    now = utcnow()
    since = now - span
    installs = db.scalars(select(Installation).where(Installation.hive_id == hive.id)).all()
    ids = [i.id for i in installs]
    r = Reading
    buckets: dict[int, list] = {}
    for inst in installs:
        if inst.ended_at and inst.ended_at < since:
            continue
        timeline = EquipmentTimeline(db, inst)
        rows = db.execute(select(r.observed_at, r.gross_g, r.cell_g, r.range_g, r.faults, r.tare_version, r.time_quality)
                          .where(r.installation_id == inst.id, r.observed_at >= since, r.observed_at <= now))
        for row in rows:
            buckets.setdefault(int(row.observed_at.timestamp()) // step, []).append((row, timeline))
    points = []
    for key in sorted(buckets):
        rows = buckets[key]
        good = [x for x in rows if x[0].gross_g is not None]
        mid = median_low(x[0].gross_g for x in good) if good else None
        row, timeline = next(x for x in good if x[0].gross_g == mid) if good else rows[-1]
        points.append({"t": row.observed_at, "gross_g": row.gross_g, "net_g": timeline.net_g(row),
                       "cell_g": row.cell_g, "range_g": row.range_g, "time_quality": row.time_quality,
                       "faults": sorted({f for x, _ in rows for f in x.faults}), "records": len(rows), "valid": len(good)})
    undated = db.scalar(select(r.id).where(r.installation_id.in_(ids), r.observed_at.is_(None)).limit(1))
    tares = db.scalars(select(Tare).where(Tare.installation_id.in_(ids), Tare.effective_at >= since)).all()
    acts = db.scalars(select(Intervention).where(
        Intervention.hive_id == hive.id, Intervention.started_at >= since, Intervention.replaced_by.is_(None),
        Intervention.voided_at.is_(None)).order_by(Intervention.started_at)).all()
    names = user_names(db, [a.operator_id for a in acts] + [t.operator_id for t in tares])
    return {"range": range, "from": since, "to": now, "step_s": step, "points": points,
            "has_undated_readings": undated is not None, "events": [event_json(a, names) for a in acts],
            "tares": [tare_json(t, names) for t in tares]}


@router.get("/hives/{hive_id}/daily")
def daily(hive_id: str, access: Auth, db: Db, days: int = Query(30, ge=1, le=366)):
    hive, apiary = access.hive(hive_id)
    since = local_day(apiary, utcnow()) - timedelta(days=days)
    rows = db.scalars(select(DailySummary).where(DailySummary.hive_id == hive.id, DailySummary.local_date > since,
                                                 DailySummary.status != "window_open").order_by(DailySummary.local_date)).all()
    return [day_json(d) for d in rows]


@router.get("/hives/{hive_id}/tares")
def tares(hive_id: str, access: Auth, db: Db):
    hive, _ = access.hive(hive_id)
    rows = db.scalars(select(Tare).join(Installation, Installation.id == Tare.installation_id)
                      .where(Installation.hive_id == hive.id).order_by(Tare.effective_at.desc())).all()
    names = user_names(db, [t.operator_id for t in rows])
    return [tare_json(t, names) for t in rows]


# --- activity log --------------------------------------------------------------------------------------

CATEGORIES = ("inspection", "feed", "harvest", "box_change", "relocation", "colony_event", "other")


class EventIn(BaseModel):
    category: str
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    open: bool = False  # an inspection that has started and will be finished later
    mass_known: bool = False
    mass_delta_g: int | None = Field(None, ge=-200_000, le=200_000)
    equipment_delta_g: int | None = Field(None, ge=-100_000, le=100_000)
    extracted_honey_g: int | None = Field(None, ge=0, le=200_000)
    notes: str | None = Field(None, max_length=2000)

    @model_validator(mode="after")
    def consistent(self):
        mass = self.mass_delta_g or 0
        if self.category not in CATEGORIES:
            raise ValueError("Unknown category")
        if self.mass_known != (self.mass_delta_g is not None):
            raise ValueError("Enter the signed mass, or mark it unknown")
        if self.equipment_delta_g is not None and not self.mass_known:
            raise ValueError("Equipment mass needs a known total mass change")
        if (self.category == "feed" and mass < 0) or (self.category == "harvest" and mass > 0):
            raise ValueError("The sign does not match: feeding adds mass, harvesting removes it")
        if self.started_at and self.ended_at and self.ended_at < self.started_at:
            raise ValueError("The end is before the start")
        return self


def _mark_event(db, hive: Hive, apiary: Apiary, *acts):
    installs = db.scalars(select(Installation.id).where(Installation.hive_id == hive.id)).all()
    for act in acts:
        day = local_day(apiary, effective_at(act))
        for inst_id in installs:
            mark_dirty(db, inst_id, [local_day(apiary, act.started_at), day, day + timedelta(days=1)])


def _build_event(body: EventIn, hive: Hive, user: User, now) -> Intervention:
    start = (body.started_at or now).astimezone(timezone.utc)
    end = None if body.open else (body.ended_at or start).astimezone(timezone.utc)
    if max(start, end or start) > now + timedelta(minutes=5):
        raise problem(422, "in_the_future", "The time of this action is in the future.")
    fields = body.model_dump(include={"category", "mass_known", "mass_delta_g", "equipment_delta_g", "extracted_honey_g", "notes"})
    return Intervention(org_id=hive.org_id, hive_id=hive.id, operator_id=user.id, started_at=start, ended_at=end, **fields)


@router.get("/hives/{hive_id}/events")
def events(hive_id: str, access: Auth, db: Db, history: bool = False):
    hive, _ = access.hive(hive_id)
    q = select(Intervention).where(Intervention.hive_id == hive.id)
    if not history:
        q = q.where(Intervention.replaced_by.is_(None), Intervention.voided_at.is_(None))
    rows = db.scalars(q.order_by(Intervention.started_at.desc()).limit(200)).all()
    names = user_names(db, [a.operator_id for a in rows])
    return [event_json(a, names) for a in rows]


@router.post("/hives/{hive_id}/events", status_code=201)
def add_event(hive_id: str, body: EventIn, access: Auth, db: Db):
    hive, apiary = access.hive(hive_id, "log")
    act = _build_event(body, hive, access.user, utcnow())
    db.add(act)
    db.flush()
    _mark_event(db, hive, apiary, act)
    audit(db, hive.org_id, access.user.id, "event.recorded", act.id, category=act.category, mass_delta_g=act.mass_delta_g)
    db.commit()
    return event_json(act, {access.user.id: access.user.display_name})


def _event(db, access, event_id) -> tuple[Intervention, Hive, Apiary]:
    act = db.get(Intervention, event_id)
    if not act:
        raise HTTPException(404, "Not found")
    hive, apiary = access.hive(act.hive_id, "log")
    act = db.get(Intervention, event_id, with_for_update=True, populate_existing=True)
    if act.replaced_by or act.voided_at:
        raise problem(409, "already_corrected", "This record was already corrected. Reload the page.")
    return act, hive, apiary


@router.put("/events/{event_id}")
def correct_event(event_id: str, body: EventIn, access: Auth, db: Db):
    """Keeps the original row and points it to its replacement."""
    old, hive, apiary = _event(db, access, event_id)
    body.started_at = body.started_at or old.started_at
    new = _build_event(body, hive, access.user, utcnow())
    db.add(new)
    db.flush()
    old.replaced_by = new.id
    _mark_event(db, hive, apiary, old, new)
    audit(db, hive.org_id, access.user.id, "event.corrected", old.id, replacement=new.id)
    db.commit()
    return event_json(new, {access.user.id: access.user.display_name})


@router.post("/events/{event_id}/finish")
def finish_event(event_id: str, access: Auth, db: Db):
    act, hive, apiary = _event(db, access, event_id)
    if act.ended_at is None:
        act.ended_at = utcnow()
        _mark_event(db, hive, apiary, act)
        audit(db, hive.org_id, access.user.id, "event.finished", act.id)
        db.commit()
    return event_json(act, user_names(db, [act.operator_id]))


@router.post("/events/{event_id}/void")
def void_event(event_id: str, access: Auth, db: Db):
    act, hive, apiary = _event(db, access, event_id)
    act.voided_at = utcnow()
    _mark_event(db, hive, apiary, act)
    audit(db, hive.org_id, access.user.id, "event.voided", act.id)
    db.commit()
    return {"ok": True}


# --- colonies ------------------------------------------------------------------------------------------

class ColonyIn(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    started_at: AwareDatetime | None = None


class ColonyEnd(BaseModel):
    reason: str = Field(min_length=1, max_length=200)


@router.post("/hives/{hive_id}/colonies", status_code=201)
def start_colony(hive_id: str, body: ColonyIn, access: Auth, db: Db):
    hive, _ = access.hive(hive_id, "log")
    colony = Colony(hive_id=hive.id, label=body.label, started_at=body.started_at or utcnow())
    db.add(colony)
    try:
        db.flush()
    except IntegrityError:
        raise problem(409, "already_occupied", "End the current colony period first.")
    audit(db, hive.org_id, access.user.id, "colony.started", colony.id)
    db.commit()
    return {"id": colony.id, "label": colony.label, "started_at": colony.started_at}


@router.post("/hives/{hive_id}/colonies/end")
def end_colony(hive_id: str, body: ColonyEnd, access: Auth, db: Db):
    hive, _ = access.hive(hive_id, "log")
    colony = db.scalar(select(Colony).where(Colony.hive_id == hive.id, Colony.ended_at.is_(None)))
    if not colony:
        raise problem(409, "not_occupied", "No colony is recorded in this hive.")
    colony.ended_at, colony.end_reason = utcnow(), body.reason
    audit(db, hive.org_id, access.user.id, "colony.ended", colony.id, reason=body.reason)
    db.commit()
    return {"ok": True}
