"""Scales: claim, tare, move, release and diagnostics."""
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..contracts import CELLS
from ..db import utcnow
from ..deps import Auth, Db, problem
from ..models import Calibration, Claim, Colony, Command, Device, Hive, Installation, Reading
from ..security import pairing_key, same
from ..services import commands
from ..services.audit import audit
from ..views import command_json, device_json, reading_json
from .auth import RateLimit
from .farm import latest

router = APIRouter(prefix="/api")
claim_failures = RateLimit(10, 600)
DUMMY_KEY = pairing_key("0000-0000-0000-0000")


# --- claim ---------------------------------------------------------------------------------------------

class ClaimIn(BaseModel):
    setup_code: str = Field(min_length=4, max_length=64)
    hive_id: str
    change_only: bool = False  # occupied hive whose empty weight is unknown


def _claim_json(c: Claim):
    return {"id": c.id, "device_id": c.device_id, "hive_id": c.hive_id, "state": c.state, "reason": c.reason,
            "installation_id": c.installation_id, "expires_at": c.expires_at}


@router.post("/devices/{device_id}/claim", status_code=202)
def claim(device_id: str, body: ClaimIn, access: Auth, db: Db):
    hive, _ = access.hive(body.hive_id, "commission")
    keys = (f"u|{access.user.id}", f"d|{device_id}")
    for key in keys:
        claim_failures.check(key)
    device = db.scalar(select(Device).where(Device.id == device_id).with_for_update())
    matches = same(device.pairing_key if device else DUMMY_KEY, pairing_key(body.setup_code))
    if not device or not matches:
        for key in keys:
            claim_failures.hit(key)
        # One answer for an unknown scale and a wrong code, so ids cannot be probed.
        raise problem(403, "setup_code_rejected", "The scale ID and setup code do not match. Check the setup label.")
    now = utcnow()
    if device.org_id:
        raise problem(409, "already_registered", "This scale is already registered. Its current owner must release it first.")
    if not commands.is_online(device, now):
        raise problem(409, "board_offline", "The scale is not online. Check its power and Wi-Fi, then try again.")
    if not device.pairing_open_until or device.pairing_open_until <= now:
        raise problem(409, "pairing_closed", "Pairing is closed. Press the setup button on the scale and try again before the window ends.")
    if db.scalar(select(Installation.id).where(Installation.hive_id == hive.id, Installation.ended_at.is_(None))):
        raise problem(409, "hive_already_has_a_scale", "This hive already has a scale.")
    if db.scalar(select(Claim.id).where(Claim.device_id == device.id, Claim.state == "pending", Claim.expires_at > now)):
        raise problem(409, "claim_in_progress", "Another registration of this scale is in progress. Wait two minutes.")
    row = commands.start_claim(db, device, org_id=hive.org_id, user_id=access.user.id, hive_id=hive.id,
                               change_only=body.change_only, now=now)
    db.commit()
    return _claim_json(row)


@router.get("/claims/{claim_id}")
def get_claim(claim_id: str, access: Auth, db: Db):
    row = db.get(Claim, claim_id)
    if not row or row.user_id != access.user.id:
        raise HTTPException(404, "Not found")
    return _claim_json(row)


# --- tare ----------------------------------------------------------------------------------------------

class TarePreviewIn(BaseModel):
    installation_id: str


class TareConfirmIn(BaseModel):
    command_id: str
    preview_command_id: str
    preview_token: str = Field(max_length=128)
    installation_id: str
    calibration_version: int
    expected_tare_version: int
    equipment: list[str] = Field(min_length=1, max_length=30)

    @field_validator("command_id", "preview_command_id")
    @classmethod
    def uuids(cls, v):
        return str(uuid.UUID(v))

    @field_validator("equipment")
    @classmethod
    def items(cls, v):
        v = [i.strip()[:80] for i in v if i.strip()]
        if not v:
            raise ValueError("List the equipment on the scale")
        return v


def _tare_target(db, access, device_id, installation_id, now):
    device, inst, hive, _ = access.installed(device_id, "commission")
    db.scalar(select(Device).where(Device.id == device.id).with_for_update())  # one tare request at a time
    if inst.id != installation_id:
        raise problem(409, "installation_changed", "The scale was moved. Reload the page.")
    if not commands.is_online(device, now):
        raise problem(409, "board_offline", "The scale is offline. Nothing was sent and nothing will run later.")
    if db.scalar(select(Colony.id).where(Colony.hive_id == hive.id, Colony.ended_at.is_(None))):
        raise problem(409, "hive_occupied", "A colony is recorded in this hive, so its empty weight cannot be measured now. "
                      "Use the change since installation instead.")
    if db.scalar(select(Command.id).where(Command.device_id == device.id, Command.state.in_(commands.OPEN),
                                          Command.type.in_(("tare_preview", "tare_confirm")), Command.expires_at > now)):
        raise problem(409, "tare_in_progress", "A tare is already running on this scale.")
    return device, inst


@router.post("/devices/{device_id}/tare-preview", status_code=202)
def tare_preview(device_id: str, body: TarePreviewIn, access: Auth, db: Db):
    now = utcnow()
    device, inst = _tare_target(db, access, device_id, body.installation_id, now)
    newest = latest(db, inst)
    if not newest or newest.gross_g is None:
        raise problem(409, "support_missing", "Not all four supports are reporting. Fix the sensor fault before taring.")
    if not device.reported_calibration_version:
        raise problem(409, "not_calibrated", "Calibrate the scale before taring.")
    cmd = commands.enqueue(db, device, "tare_preview", {"calibration_version": device.reported_calibration_version}, now,
                           get_settings().tare_preview_timeout_s, installation_id=inst.id, org_id=inst.org_id,
                           user_id=access.user.id)
    audit(db, inst.org_id, access.user.id, "tare.preview_requested", device.id, command=cmd.id)
    db.commit()
    return command_json(cmd)


@router.post("/devices/{device_id}/tare-confirm", status_code=202)
def tare_confirm(device_id: str, body: TareConfirmIn, access: Auth, db: Db):
    now = utcnow()
    access.installed(device_id, "commission")
    prior = db.get(Command, body.command_id)
    if prior:  # same request again: report the original, never act twice
        if prior.device_id != device_id or prior.type != "tare_confirm" or prior.requested_by != access.user.id:
            raise problem(409, "command_id_used", "Start the tare again.")
        return command_json(prior)
    device, inst = _tare_target(db, access, device_id, body.installation_id, now)
    preview = db.get(Command, body.preview_command_id)
    result = (preview.result or {}) if preview else {}
    if (not preview or preview.type != "tare_preview" or preview.state != "applied" or preview.device_id != device.id
            or preview.installation_id != inst.id or not same(str(result.get("preview_token", "")), body.preview_token)):
        raise problem(409, "preview_invalid", "This measurement is no longer valid. Measure again.")
    expires = commands.parse_time(result.get("expires_at"))
    if not expires or expires <= now:
        raise problem(409, "preview_expired", "The measurement expired before it was confirmed. Measure again.")
    if not body.calibration_version == result.get("calibration_version") == device.reported_calibration_version:
        raise problem(409, "calibration_changed", "The calibration changed after the measurement. Measure again.")
    if (device.reported_tare_version or 0) != body.expected_tare_version:
        raise problem(409, "tare_changed", "Another tare was applied in the meantime. Reload the page.")
    ttl = min(get_settings().command_timeout_s, max(1, int((expires - now).total_seconds())))
    params = {"preview_token": body.preview_token, "calibration_version": body.calibration_version,
              "expected_tare_version": body.expected_tare_version}
    context = {"equipment": body.equipment, "preview": preview.id, "range_g": result.get("range_g"),
               "valid_seconds": result.get("valid_seconds")}
    cmd = commands.enqueue(db, device, "tare_confirm", params, now, ttl, installation_id=inst.id, org_id=inst.org_id,
                           user_id=access.user.id, command_id=body.command_id, context=context)
    audit(db, inst.org_id, access.user.id, "tare.confirm_requested", device.id, command=cmd.id,
          mass_g=result.get("mass_g"), equipment=body.equipment)
    db.commit()
    return command_json(cmd)


@router.get("/commands/{command_id}")
def get_command(command_id: str, access: Auth, db: Db):
    cmd = db.get(Command, command_id)
    if not cmd or not cmd.installation_id:
        raise HTTPException(404, "Not found")
    access.hive(db.get(Installation, cmd.installation_id).hive_id, "commission")
    return command_json(cmd)


# --- move and release ----------------------------------------------------------------------------------

class MoveIn(BaseModel):
    hive_id: str
    change_only: bool = False


def _owned(db, access, device_id) -> Device:
    device = db.scalar(select(Device).where(Device.id == device_id).with_for_update())
    if not device or not device.org_id or device.org_id not in access.memberships:
        raise HTTPException(404, "Not found")
    return device


@router.post("/devices/{device_id}/move")
def move(device_id: str, body: MoveIn, access: Auth, db: Db):
    """Close the current installation and open a new one. Earlier readings stay with the earlier hive."""
    device = _owned(db, access, device_id)
    old = commands.current_installation(db, device.id)
    if old:
        access.hive(old.hive_id, "commission")
    hive, _ = access.hive(body.hive_id, "commission")
    if hive.org_id != device.org_id:
        raise HTTPException(404, "Not found")
    now = utcnow()
    if old:
        old.ended_at, old.end_reason = now, "moved"
        db.flush()
    inst = Installation(org_id=hive.org_id, device_id=device.id, hive_id=hive.id, started_at=now, change_only=body.change_only)
    db.add(inst)
    try:
        db.flush()
    except IntegrityError:
        raise problem(409, "hive_already_has_a_scale", "This hive already has a scale.")
    commands.enqueue(db, device, "set_installation", {"installation_id": inst.id}, now, 60, installation_id=inst.id,
                     org_id=inst.org_id)
    audit(db, hive.org_id, access.user.id, "device.moved", device.id, installation=inst.id, hive=hive.id)
    db.commit()
    return {"installation_id": inst.id, "hive_id": hive.id}


@router.post("/devices/{device_id}/release")
def release(device_id: str, access: Auth, db: Db):
    """End ownership. History stays here; the next owner needs the setup code and the physical pairing window."""
    device = _owned(db, access, device_id)
    org_id = device.org_id
    access.org(org_id, "manage")
    now = utcnow()
    if inst := commands.current_installation(db, device.id):
        inst.ended_at, inst.end_reason = now, "released"
    device.org_id = None
    commands.enqueue(db, device, "set_installation", {"installation_id": None}, now, 60)
    audit(db, org_id, access.user.id, "device.released", device.id)
    db.commit()
    return {"ok": True}


# --- list and diagnostics ------------------------------------------------------------------------------

@router.get("/orgs/{org_id}/devices")
def list_devices(org_id: str, access: Auth, db: Db):
    allowed = {a.id for a in access.apiaries(org_id)}
    manage = access.allowed(org_id, "manage")
    now = utcnow()
    rows = db.execute(select(Device, Hive)
                      .outerjoin(Installation, (Installation.device_id == Device.id) & Installation.ended_at.is_(None))
                      .outerjoin(Hive, Hive.id == Installation.hive_id)
                      .where(Device.org_id == org_id).order_by(Device.id)).all()
    return [{**device_json(d, now), "hive": h and {"id": h.id, "name": h.name}} for d, h in rows
            if (h and h.apiary_id in allowed) or (not h and manage)]


@router.get("/devices/{device_id}/diagnostics")
def diagnostics(device_id: str, access: Auth, db: Db):
    device, inst, hive, _ = access.installed(device_id)
    status = device.last_status or {}
    newest = latest(db, inst)
    cal = db.scalar(select(Calibration).where(Calibration.device_id == device.id,
                                              Calibration.version == device.reported_calibration_version))
    count = select(func.count()).select_from(Reading)
    unassigned = db.scalar(count.where(Reading.device_id == device.id, Reading.reported_installation_id == inst.id,
                                       Reading.installation_id.is_(None)))
    undated = db.scalar(count.where(Reading.installation_id == inst.id, Reading.observed_at.is_(None)))
    cells = []
    for i, name in enumerate(CELLS):
        live = (status.get("cells") or [{}] * 4)[i]
        cells.append({"cell": i + 1, "name": name, "dt": f"D{3 + i * 2}", "sck": f"D{2 + i * 2}",
                      "grams": newest.cell_g[i] if newest else None,
                      **{k: live.get(k) for k in ("raw", "age_ms", "spread", "count", "fault")}})
    return {"device": device_json(device, utcnow()), "hive": {"id": hive.id, "name": hive.name}, "installation_id": inst.id,
            "cells": cells, "last_reading": newest and reading_json(newest, None), "boot_id": device.boot_id,
            **{k: status.get(k) for k in ("uptime_s", "reset_reason", "rssi_dbm", "queue_depth", "queue_dropped")},
            "calibration": cal and {"version": cal.version, "pairs": cal.pairs, "first_reported_at": cal.first_reported_at},
            "undated_readings": undated, "unassigned_readings": unassigned}
