"""JSON shapes returned by several routes."""
from datetime import datetime

from sqlalchemy import select

from .models import Alert, Apiary, Command, DailySummary, Device, Intervention, Reading, Tare, User
from .services.commands import is_online

CONNECTED_WITHIN_S = 300


def user_names(db, ids) -> dict[str, str]:
    ids = {i for i in ids if i}
    return dict(db.execute(select(User.id, User.display_name).where(User.id.in_(ids))).tuples().all()) if ids else {}


def apiary_json(a: Apiary, access) -> dict:
    visible = access.can_locate(a.org_id)
    out = {"id": a.id, "org_id": a.org_id, "name": a.name, "timezone": a.timezone, "baseline_start": a.baseline_start,
           "baseline_minutes": a.baseline_minutes, "has_location": a.latitude is not None, "location_visible": visible}
    if visible and a.latitude is not None:
        out["location"] = {"latitude": a.latitude, "longitude": a.longitude, "source": a.location_source}
    return out


def device_json(d: Device, now: datetime) -> dict:
    return {"id": d.id, "synthetic": d.synthetic, "firmware": d.firmware, "connected": is_online(d, now, CONNECTED_WITHIN_S),
            "ready_for_commands": is_online(d, now), "last_contact_at": d.last_contact_at,
            "calibration_version": d.reported_calibration_version, "tare_version": d.reported_tare_version}


def reading_json(r: Reading, net) -> dict:
    return {"observed_at": r.observed_at, "received_at": r.received_at, "time_quality": r.time_quality, "gross_g": r.gross_g,
            "net_g": net, "cell_g": r.cell_g, "raw": r.raw, "range_g": r.range_g, "valid_seconds": r.valid_seconds,
            "window_s": r.window_s, "faults": r.faults, "calibration_version": r.calibration_version,
            "tare_version": r.tare_version, "rssi_dbm": r.rssi_dbm}


def day_json(d: DailySummary) -> dict:
    return {"date": d.local_date, "baseline_g": d.baseline_g, "valid_minutes": d.valid_minutes,
            "observed_change_g": d.observed_change_g, "external_change_g": d.external_change_g,
            "adjusted_change_g": d.adjusted_change_g, "status": d.status, "algorithm": d.algorithm}


def alert_json(a: Alert, hive_name: str | None = None, names=None, tz: str | None = None) -> dict:
    return {"id": a.id, "hive_id": a.hive_id, "hive_name": hive_name, "timezone": tz, "device_id": a.device_id, "rule": a.rule,
            "severity": a.severity, "evidence": a.evidence, "first_seen": a.first_seen, "last_seen": a.last_seen,
            "acknowledged_at": a.acknowledged_at, "acknowledged_by": (names or {}).get(a.acknowledged_by),
            "resolved_at": a.resolved_at, "resolution": a.resolution, "outcome": a.outcome, "outcome_note": a.outcome_note}


def event_json(a: Intervention, names) -> dict:
    return {"id": a.id, "category": a.category, "started_at": a.started_at, "ended_at": a.ended_at,
            "mass_known": a.mass_known, "mass_delta_g": a.mass_delta_g, "equipment_delta_g": a.equipment_delta_g,
            "extracted_honey_g": a.extracted_honey_g, "notes": a.notes, "operator": names.get(a.operator_id),
            "created_at": a.created_at, "replaced_by": a.replaced_by, "voided_at": a.voided_at}


def tare_json(t: Tare, names) -> dict:
    return {"id": t.id, "installation_id": t.installation_id, "device_id": t.device_id, "version": t.version,
            "mass_g": t.mass_g, "equipment": t.equipment, "method": t.method, "range_g": t.range_g,
            "valid_seconds": t.valid_seconds, "calibration_version": t.calibration_version,
            "effective_at": t.effective_at, "operator": names.get(t.operator_id)}


def command_json(c: Command) -> dict:
    return {"id": c.id, "type": c.type, "device_id": c.device_id, "installation_id": c.installation_id, "state": c.state,
            "reason": c.reason, "result": c.result, "created_at": c.created_at, "expires_at": c.expires_at,
            "finished_at": c.finished_at}
