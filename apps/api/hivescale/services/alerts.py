"""Pilot engineering rules. They ask for an inspection and never name a biological cause.
Thresholds are starting points and need Ethiopian field data."""
from datetime import datetime, timedelta
from statistics import median

from sqlalchemy import select

from ..config import get_settings
from ..models import Alert, DailySummary, Device, Installation, Reading
from .weights import active_interventions, effective_at

LOSS_G = 1000
NOISE_FACTOR = 5
PERSIST = timedelta(minutes=10)
DRIFT_G = 100  # daily change smaller than this is treated as drift until drift is measured
CONNECTION_RULES = ("board_offline", "telemetry_missing", "sensor_fault")


def _open(db, inst: Installation, rule: str) -> Alert | None:
    return db.scalar(select(Alert).where(Alert.installation_id == inst.id, Alert.rule == rule, Alert.resolved_at.is_(None)))


def raise_alert(db, inst: Installation, rule, severity, evidence, now, first_seen=None) -> Alert:
    alert = _open(db, inst, rule)
    if alert:  # group repeats into one alert
        alert.last_seen, alert.evidence = now, {**alert.evidence, **evidence}
        return alert
    alert = Alert(org_id=inst.org_id, hive_id=inst.hive_id, device_id=inst.device_id, installation_id=inst.id, rule=rule,
                  severity=severity, evidence=evidence, first_seen=first_seen or now, last_seen=now)
    db.add(alert)
    db.flush()
    return alert


def _clear(db, inst, rule, now):
    if alert := _open(db, inst, rule):
        alert.resolved_at, alert.resolution = now, "cleared"


def evaluate(db, inst: Installation, device: Device, now: datetime):
    missing_after = timedelta(minutes=get_settings().telemetry_missing_minutes)
    newest = db.scalars(select(Reading).where(Reading.installation_id == inst.id, Reading.observed_at.is_not(None))
                        .order_by(Reading.observed_at.desc(), Reading.id.desc()).limit(2)).all()
    contact = max(filter(None, (device.last_contact_at, inst.started_at)))
    measured = max(newest[0].observed_at if newest else inst.started_at, inst.started_at)
    state = None
    if now - contact > missing_after or not device.online and now - measured > missing_after:
        state = "board_offline"
        raise_alert(db, inst, state, "warning", {"last_contact_at": contact.isoformat()}, now, contact)
    elif now - measured > missing_after:
        state = "telemetry_missing"
        raise_alert(db, inst, state, "warning", {"last_measurement_at": measured.isoformat(),
                                                 "note": "The board is online but sends no measurements."}, now, measured)
    elif len(newest) == 2 and all(r.gross_g is None for r in newest):
        state = "sensor_fault"
        raise_alert(db, inst, state, "warning", {"faults": newest[0].faults, "cell_g": newest[0].cell_g}, now,
                    newest[1].observed_at)
    for rule in CONNECTION_RULES:
        if rule != state:
            _clear(db, inst, rule, now)
    if state is None:
        rapid_loss(db, inst, now)


def rapid_loss(db, inst: Installation, now: datetime) -> Alert | None:
    """Stable five-minute medians before and after a step, held for ten minutes."""
    horizon = now - timedelta(minutes=get_settings().alert_max_age_minutes)
    rows = db.scalars(select(Reading).where(
        Reading.installation_id == inst.id, Reading.observed_at > horizon, Reading.observed_at <= now,
        Reading.time_quality == "synced").order_by(Reading.observed_at)).all()
    if len(rows) < 13:
        return None
    last = rows[-1].observed_at
    tail = [r for r in rows if r.observed_at > last - PERSIST]
    if len(tail) < 8 or any(r.gross_g is None for r in tail):
        return None
    half = last - PERSIST / 2
    late = [[r.gross_g for r in tail if r.observed_at <= half], [r.gross_g for r in tail if r.observed_at > half]]
    if not all(late):
        return None
    after = max(median(part) for part in late)  # the weaker half must still show the loss
    candidates = []
    for step in rows:
        if step.observed_at > last - PERSIST:
            break
        pre = [r for r in rows if step.observed_at - timedelta(minutes=5) < r.observed_at <= step.observed_at]
        if len(pre) < 4 or any(r.gross_g is None for r in pre):
            continue
        candidates.append((median(r.gross_g for r in pre) - after, step.observed_at, pre))
    if not candidates:
        return None
    largest = max(c[0] for c in candidates)
    # The latest moment that still showed nearly the full weight is the best estimate of the step.
    loss, step_at, pre = [c for c in candidates if c[0] >= 0.9 * largest][-1] if largest > 0 else candidates[-1]
    noise = median(r.range_g or 0 for r in pre)
    if loss <= LOSS_G or loss <= NOISE_FACTOR * noise:
        return None
    span = [r for r in rows if r.observed_at >= pre[0].observed_at]
    if any(r.gross_g is None for r in span) or len({r.calibration_version for r in span}) != 1:
        return None  # a faulty support or new calibration cannot prove a loss
    margin = timedelta(minutes=15)
    for act in active_interventions(db, inst.hive_id, until=last):
        if act.ended_at is None or (act.started_at - margin <= last and effective_at(act) >= step_at - margin):
            return None  # someone was working on the hive
    seen = db.scalar(select(Alert).where(Alert.installation_id == inst.id, Alert.rule == "rapid_loss",
                                         Alert.resolved_at.is_not(None), Alert.last_seen >= step_at))
    if seen:
        return None  # already reviewed
    return raise_alert(db, inst, "rapid_loss", "critical",
                       {"loss_g": round(loss), "before_g": round(median(r.gross_g for r in pre)), "after_g": round(after),
                        "noise_g": round(noise), "step_at": step_at.isoformat(),
                        "cells_before_g": pre[-1].cell_g, "cells_after_g": rows[-1].cell_g}, now, step_at)


def stores_review(db, inst: Installation, now: datetime):
    days = db.scalars(select(DailySummary).where(DailySummary.installation_id == inst.id, DailySummary.status != "window_open")
                      .order_by(DailySummary.local_date.desc()).limit(4)).all()
    # A missing newest baseline, for example while offline, does not erase the trend before it.
    days = days[1:] if days and days[0].status != "ok" else days[:3]
    consecutive = len(days) == 3 and (days[0].local_date - days[2].local_date).days == 2
    if consecutive and now.date() - days[0].local_date <= timedelta(days=2) and all(
            d.status == "ok" and d.adjusted_change_g < -DRIFT_G for d in days):
        dates = [d.local_date.isoformat() for d in days]
        done = db.scalar(select(Alert).where(Alert.installation_id == inst.id, Alert.rule == "stores_review",
                                             Alert.resolved_at.is_not(None),
                                             Alert.evidence["newest_day"].astext >= dates[0]))
        if not done:
            raise_alert(db, inst, "stores_review", "warning",
                        {"newest_day": dates[0], "days": dates, "changes_g": [d.adjusted_change_g for d in days]}, now)
    elif days and days[0].status == "ok" and days[0].adjusted_change_g >= -DRIFT_G:
        _clear(db, inst, "stores_review", now)


def evaluate_all(db, now: datetime):
    rows = db.execute(select(Installation, Device).join(Device, Device.id == Installation.device_id)
                      .where(Installation.ended_at.is_(None))).all()
    for inst, device in rows:
        evaluate(db, inst, device, now)
        stores_review(db, inst, now)
