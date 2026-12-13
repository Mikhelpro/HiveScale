"""Turns broker messages into rows. No MQTT here, so every rule is testable against the database alone.

process() returns (topic, payload) messages that may be published only after the caller commits."""
import json
import logging
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from ..contracts import schema_error, topic as make_topic
from ..models import Apiary, BootAnchor, Calibration, Device, Hive, Installation, RawMessage, Reading
from . import commands
from .daily import local_day, mark_dirty, window

log = logging.getLogger("hivescale.ingest")
TOPIC_RE = re.compile(r"^hivescale/v1/devices/([^/]+)/(telemetry|status|ack)$")
MAX_BYTES = 16_384
MAX_FUTURE = timedelta(minutes=5)
EARLIEST = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _cached(db, cls, key):
    """Keeps strong references for one batch, so a replay does not reload the same rows per message."""
    cache = db.info.setdefault("ingest_cache", {})
    if (cls, key) not in cache:
        cache[cls, key] = db.get(cls, key)
        if cache[cls, key] is None:
            return cache.pop((cls, key))
    return cache[cls, key]


def _installations(db, device_id: str) -> list[Installation]:
    cache = db.info.setdefault("ingest_cache", {})
    key = (Installation, "of", device_id)
    if key not in cache:
        cache[key] = db.scalars(select(Installation).where(Installation.device_id == device_id)).all()
    return cache[key]


def process_batch(db, items) -> list[tuple[str, dict]]:
    """Fast path: the whole batch in one transaction. One bad row only slows its own batch down."""
    db.info.pop("ingest_cache", None)
    out = []
    try:
        with db.begin_nested():
            for topic, body, retained, at in items:
                out += process(db, topic, body, retained, at)
        return out
    except SQLAlchemyError as e:
        if getattr(e, "connection_invalidated", False):
            raise
    out = []
    for topic, body, retained, at in items:
        db.info.pop("ingest_cache", None)
        try:
            with db.begin_nested():
                out += process(db, topic, body, retained, at)
        except SQLAlchemyError as e:
            if getattr(e, "connection_invalidated", False):
                raise
            log.exception("message on %s could not be processed", topic)
    return out


def process(db, topic: str, body: bytes, retained: bool, now: datetime) -> list[tuple[str, dict]]:
    raw = RawMessage(topic=topic, payload=body[:MAX_BYTES].decode("utf-8", "replace").replace("\x00", ""), received_at=now)
    db.add(raw)
    match = TOPIC_RE.match(topic)
    if not match:
        raw.error = "unknown_topic"
        return []
    device_id, kind = match.groups()
    try:
        data = json.loads(body) if len(body) <= MAX_BYTES else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raw.error = "not_a_json_object"
        return []
    if data.get("device_id") != device_id:
        raw.error = "identity_mismatch"  # never answer: the topic owner did not say this about itself
        return []
    error = schema_error(kind, data)
    device = _cached(db, Device, device_id) if not error else None
    if not error and not device:
        error = "unknown_device"
    if kind == "telemetry":
        if not error:
            error = _impossible(data)
        if error:
            raw.error = error
            return _receipt(data, "rejected", now, "invalid") if _receiptable(data) else []
        with db.no_autoflush:
            return _telemetry(db, device, data, retained, now, raw)
    if error:
        raw.error = error
        return []
    db.info.pop("ingest_cache", None)  # commands can change installations
    if kind == "status":
        _status(db, device, data, retained, now)
    elif not retained:
        _contact(device, now)
        raw.error = commands.handle_ack(db, device, data, now)
    return []


def _receiptable(d):
    return isinstance(d.get("boot_id"), str) and len(d["boot_id"]) == 36 and type(d.get("seq")) is int and d["seq"] >= 0


def _receipt(d, state, now, reason=None):
    return [(make_topic(d["device_id"], "receipt"), {"schema": 1, "device_id": d["device_id"], "boot_id": d["boot_id"],
             "seq": d["seq"], "state": state, "reason": reason, "received_at": commands.iso(now)})]


def _impossible(d) -> str | None:
    """Reject records that contradict themselves, above all a total with a missing support."""
    missing = any(c is None for c in d["cell_g"])
    if missing and d["gross_g"] is not None:
        return "total_with_missing_support"
    if d["gross_g"] is not None and d["gross_g"] != sum(d["cell_g"]):
        return "total_is_not_the_sum"
    if d["valid_seconds"] > d["window_s"]:
        return "valid_seconds_exceed_window"
    if d["clock_synced"] and d["observed_at"] is None:
        return "synced_without_time"
    return None


def _contact(device: Device, now):
    if device.last_contact_at is None or now > device.last_contact_at:
        device.last_contact_at = now


def installation_at(db, device_id: str, at: datetime, reported: str | None) -> Installation | None:
    """The installation that was active when the mass was measured. A disagreement between the board
    and the trusted record leaves the reading unassigned rather than risk showing it to another owner."""
    inst = next((i for i in _installations(db, device_id)
                 if i.started_at <= at and (i.ended_at is None or i.ended_at > at)), None)
    return inst if inst and reported in (None, inst.id) else None


def _telemetry(db, device, d, retained, now, raw):
    observed = commands.parse_time(d["observed_at"]) if d["clock_synced"] else None
    if observed and not EARLIEST <= observed <= now + MAX_FUTURE:
        observed, raw.error = None, "implausible_time"
    quality = "synced" if observed else "uncertain"
    anchor = _cached(db, BootAnchor, (device.id, d["boot_id"]))
    if observed and not anchor:
        anchor = BootAnchor(device_id=device.id, boot_id=d["boot_id"], uptime_s=d["uptime_s"], observed_at=observed)
        db.add(anchor)
        db.flush()
        _recover(db, anchor)
    elif not observed and anchor:
        observed = anchor.observed_at - timedelta(seconds=anchor.uptime_s - d["uptime_s"])
        quality = "recovered"
    if observed:
        inst = installation_at(db, device.id, observed, d["installation_id"])
    else:
        inst = next((i for i in _installations(db, device.id) if i.id == d["installation_id"]), None)
    values = {k: d[k] for k in ("boot_id", "seq", "uptime_s", "window_s", "valid_seconds", "cell_g", "gross_g", "range_g",
                                "calibration_version", "tare_version", "faults", "firmware")}
    new_id = db.execute(insert(Reading).values(
        device_id=device.id, installation_id=inst.id if inst else None, reported_installation_id=d["installation_id"],
        observed_at=observed, time_quality=quality, received_at=now, raw=d.get("raw"), rssi_dbm=d.get("rssi_dbm"), **values
    ).on_conflict_do_nothing(index_elements=["device_id", "boot_id", "seq"]).returning(Reading.id)).scalar()
    if not retained:
        _contact(device, now)
    if new_id is None:
        return _receipt(d, "duplicate", now)
    if d["installation_id"] and not inst:
        raw.error = "installation_conflict"
    if inst and observed:
        _after_insert(db, inst, observed, d["gross_g"])
    return _receipt(d, "stored", now)


def _after_insert(db, inst: Installation, observed: datetime, gross):
    if gross is not None and (inst.start_reference_at is None or observed < inst.start_reference_at):
        inst.start_reference_g, inst.start_reference_at = gross, observed
    apiary = _cached(db, Apiary, _cached(db, Hive, inst.hive_id).apiary_id)
    day = local_day(apiary, observed)
    start, end = window(apiary, day)
    if start <= observed < end:  # only these readings can change a baseline
        mark_dirty(db, inst.id, [day])


def _recover(db, anchor: BootAnchor):
    rows = db.scalars(select(Reading).where(Reading.device_id == anchor.device_id, Reading.boot_id == anchor.boot_id,
                                            Reading.observed_at.is_(None))).all()
    for r in rows:
        r.observed_at = anchor.observed_at - timedelta(seconds=anchor.uptime_s - r.uptime_s)
        r.time_quality = "recovered"
        inst = installation_at(db, r.device_id, r.observed_at, r.reported_installation_id)
        r.installation_id = inst.id if inst else None
        if inst:
            _after_insert(db, inst, r.observed_at, r.gross_g)


def _status(db, device, d, retained, now):
    if not d["online"]:
        # A last will belongs to one boot. A late one must not mark a restarted board offline.
        if device.boot_id in (None, d["boot_id"]):
            device.online = False
        return
    if retained:
        # Broker memory, not contact. It may fill gaps but never refreshes ages.
        if device.boot_id is None:
            device.boot_id = d["boot_id"]
        return
    device.online, device.boot_id = True, d["boot_id"]
    _contact(device, now)
    device.firmware = d.get("firmware") or device.firmware
    device.last_status = d
    device.pairing_open_until = now + timedelta(seconds=90) if d.get("pairing_open") else None
    if cal := d.get("calibration"):
        device.reported_calibration_version = cal["version"]
        if cal["version"]:
            db.execute(insert(Calibration).values(device_id=device.id, version=cal["version"], pairs=cal.get("pairs"),
                                                  id=f"cal_{device.id}_{cal['version']}", first_reported_at=now)
                       .on_conflict_do_nothing())
    if tare := d.get("tare"):
        device.reported_tare_version = tare["version"]
    commands.reconcile(db, device, d, now)


def purge_raw(db, now, days: int) -> int:
    return db.execute(RawMessage.__table__.delete().where(RawMessage.received_at < now - timedelta(days=days))).rowcount
