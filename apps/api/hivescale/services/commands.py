"""Board commands: transactional outbox, acknowledgement handling and reconciliation.

A command id is idempotent on the board, so the worker may resend the same id until it expires. After
expiry nothing is resent: a confirm without an answer becomes `unconfirmed` and is settled only by what
the board later reports."""
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..models import Claim, Command, Device, Installation, Tare
from ..security import claim_proof, same
from .audit import audit

OPEN = ("pending", "sent")
CONTACT_FRESH_S = 90


def iso(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(value) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def is_online(device: Device, now: datetime, fresh_s=CONTACT_FRESH_S) -> bool:
    return bool(device.online and device.last_contact_at and (now - device.last_contact_at).total_seconds() <= fresh_s)


def enqueue(db, device: Device, type_: str, params: dict, now: datetime, ttl_s: int, *, installation_id=None,
            org_id=None, user_id=None, command_id=None, context=None) -> Command:
    cmd = Command(id=command_id or str(uuid.uuid4()), org_id=org_id, device_id=device.id, installation_id=installation_id,
                  type=type_, params=params, context=context or {}, requested_by=user_id, created_at=now,
                  expires_at=now + timedelta(seconds=ttl_s), next_attempt_at=now, state="pending", attempts=0)
    db.add(cmd)
    db.flush()
    return cmd


def wire(cmd: Command) -> dict:
    return {"schema": 1, "command_id": cmd.id, "device_id": cmd.device_id, "type": cmd.type,
            "installation_id": cmd.installation_id, "issued_at": iso(cmd.created_at),
            "expires_at": iso(cmd.expires_at), "params": cmd.params}


def due(db, now: datetime, limit=50) -> list[Command]:
    """Settle expired commands and return those to send. Caller commits before publishing."""
    s = get_settings()
    rows = db.scalars(select(Command).where(Command.state.in_(OPEN), Command.next_attempt_at <= now)
                      .order_by(Command.created_at).limit(limit).with_for_update(skip_locked=True)).all()
    send = []
    for cmd in rows:
        if now >= cmd.expires_at:
            maybe_applied = cmd.attempts > 0 and cmd.type == "tare_confirm"
            _finish(db, cmd, "unconfirmed" if maybe_applied else "expired", now,
                    "no_acknowledgement" if cmd.attempts else "not_delivered")
            continue
        cmd.state = "sent"
        cmd.attempts += 1
        backoff = min(60, s.command_retry_s * 2 ** (cmd.attempts - 1))
        cmd.next_attempt_at = min(now + timedelta(seconds=backoff), cmd.expires_at)
        send.append(cmd)
    return send


def _finish(db, cmd: Command, state: str, now: datetime, reason=None, result=None):
    cmd.state, cmd.reason, cmd.finished_at = state, reason, now
    if result is not None:
        cmd.result = result
    audit(db, cmd.org_id, None, f"command.{state}", cmd.id, type=cmd.type, device=cmd.device_id, reason=reason)
    if cmd.type == "claim_challenge":
        _settle_claim(db, cmd, now)


def handle_ack(db, device: Device, ack: dict, now: datetime) -> str | None:
    """Returns a quarantine reason, or None when handled."""
    cmd = db.scalar(select(Command).where(Command.id == ack["command_id"]).with_for_update())
    if not cmd or cmd.device_id != device.id or cmd.type != ack["type"]:
        return "ack_unknown_command"
    if cmd.state not in OPEN + ("unconfirmed",):
        return None  # duplicate acknowledgement
    outcome, result = ack["outcome"], ack.get("result") or {}
    if outcome != "applied":
        _finish(db, cmd, outcome, now, ack.get("reason") or outcome, result)
        return None
    if cmd.type == "tare_confirm":
        if not isinstance(result.get("tare_version"), int) or not isinstance(result.get("mass_g"), int):
            return "ack_incomplete"
        _record_tare(db, cmd, result["tare_version"], result["mass_g"], parse_time(result.get("applied_at")) or now, now)
    _finish(db, cmd, "applied", now, None, result)
    return None


def _record_tare(db, cmd: Command, version: int, mass_g: int, applied_at: datetime, now: datetime):
    if db.scalar(select(Tare).where(Tare.command_id == cmd.id)):
        return
    ctx = cmd.context
    db.add(Tare(installation_id=cmd.installation_id, device_id=cmd.device_id, version=version, mass_g=mass_g,
                calibration_version=cmd.params.get("calibration_version"), equipment=ctx.get("equipment", []),
                method="measured", range_g=ctx.get("range_g"), valid_seconds=ctx.get("valid_seconds"),
                effective_at=applied_at, operator_id=cmd.requested_by, command_id=cmd.id))
    inst = db.get(Installation, cmd.installation_id)
    inst.change_only = False
    audit(db, cmd.org_id, cmd.requested_by, "tare.applied", cmd.installation_id, version=version, mass_g=mass_g)


def reconcile(db, device: Device, status: dict, now: datetime):
    """Settle lost acknowledgements from the state persisted on the board."""
    tare = status.get("tare") or {}
    if tare.get("command_id") and tare.get("version"):
        cmd = db.scalar(select(Command).where(Command.id == tare["command_id"], Command.device_id == device.id,
                                              Command.type == "tare_confirm",
                                              Command.state.in_(OPEN + ("unconfirmed",))).with_for_update())
        if cmd and isinstance(tare.get("mass_g"), int):
            at = parse_time(tare.get("applied_at")) or now
            _record_tare(db, cmd, tare["version"], tare["mass_g"], at, now)
            _finish(db, cmd, "applied", now, "reconciled_from_status",
                    {"tare_version": tare["version"], "mass_g": tare["mass_g"], "applied_at": iso(at)})
    # The board must learn its current installation. This is idempotent configuration, not an action.
    inst = current_installation(db, device.id)
    want = inst.id if inst else None
    if "installation_id" in status and status["installation_id"] != want:
        busy = db.scalar(select(Command.id).where(Command.device_id == device.id, Command.type == "set_installation",
                                                  Command.state.in_(OPEN)))
        if not busy:
            enqueue(db, device, "set_installation", {"installation_id": want}, now, 60, installation_id=want,
                    org_id=device.org_id)


def current_installation(db, device_id: str) -> Installation | None:
    return db.scalar(select(Installation).where(Installation.device_id == device_id, Installation.ended_at.is_(None)))


# --- claims -----------------------------------------------------------------------------------------

def start_claim(db, device: Device, *, org_id, user_id, hive_id, change_only, now) -> Claim:
    ttl = get_settings().claim_timeout_s
    nonce = secrets.token_hex(16)
    cmd = enqueue(db, device, "claim_challenge", {"nonce": nonce}, now, ttl, org_id=org_id, user_id=user_id)
    claim = Claim(device_id=device.id, org_id=org_id, user_id=user_id, hive_id=hive_id, change_only=change_only,
                  nonce=nonce, command_id=cmd.id, created_at=now, expires_at=cmd.expires_at)
    db.add(claim)
    audit(db, org_id, user_id, "claim.started", device.id, hive=hive_id)
    return claim


def _settle_claim(db, cmd: Command, now: datetime):
    claim = db.scalar(select(Claim).where(Claim.command_id == cmd.id).with_for_update())
    if not claim or claim.state != "pending":
        return
    device = db.scalar(select(Device).where(Device.id == claim.device_id).with_for_update())

    def fail(reason):
        claim.state, claim.reason = "failed", reason
        audit(db, claim.org_id, claim.user_id, "claim.failed", device.id, reason=reason)

    if cmd.state != "applied":
        return fail(cmd.reason or cmd.state)
    proof = (cmd.result or {}).get("proof")
    if not isinstance(proof, str) or not same(proof, claim_proof(device.pairing_key, device.id, claim.nonce)):
        return fail("proof_mismatch")
    if now > claim.expires_at:
        return fail("expired")
    if device.org_id:
        return fail("already_registered")
    inst = Installation(org_id=claim.org_id, device_id=device.id, hive_id=claim.hive_id, started_at=now,
                        change_only=claim.change_only)
    try:
        with db.begin_nested():
            db.add(inst)
            db.flush()
    except IntegrityError:
        return fail("hive_already_has_a_scale")
    device.org_id, device.pairing_open_until = claim.org_id, None
    claim.state, claim.installation_id = "completed", inst.id
    enqueue(db, device, "set_installation", {"installation_id": inst.id}, now, 60, installation_id=inst.id, org_id=claim.org_id)
    audit(db, claim.org_id, claim.user_id, "claim.completed", device.id, installation=inst.id, hive=claim.hive_id)
