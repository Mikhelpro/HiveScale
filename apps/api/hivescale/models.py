"""Database model. Three lifetimes stay separate: electronics (devices), equipment (hives) and
occupancy (colonies). An installation joins one device to one hive for a time interval."""
import secrets
from datetime import date, datetime

from sqlalchemy import (ARRAY, BigInteger, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer,
                        String, Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

ROLES = ("viewer", "beekeeper", "technician", "owner")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), str: Text, dict: JSONB, list: JSONB}


def pk(prefix: str):
    return mapped_column(String(64), primary_key=True, default=lambda: new_id(prefix))


def fk(target: str, **kw):
    return mapped_column(String(64), ForeignKey(target), **kw)


def created():
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[str] = pk("org")
    name: Mapped[str]
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created()


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = pk("usr")
    email: Mapped[str] = mapped_column(Text, unique=True)  # stored lower case
    display_name: Mapped[str]
    password_hash: Mapped[str | None]  # local development sign-in only
    oidc_issuer: Mapped[str | None]
    oidc_subject: Mapped[str | None]
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created()
    __table_args__ = (UniqueConstraint("oidc_issuer", "oidc_subject"),)


class UserSession(Base):
    __tablename__ = "user_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = fk("users.id", index=True)
    csrf_token: Mapped[str]
    created_at: Mapped[datetime] = created()
    expires_at: Mapped[datetime]


class Membership(Base):
    __tablename__ = "memberships"
    id: Mapped[str] = pk("mem")
    user_id: Mapped[str] = fk("users.id")
    org_id: Mapped[str] = fk("organizations.id", index=True)
    role: Mapped[str]
    all_apiaries: Mapped[bool] = mapped_column(Boolean, default=True)
    can_view_location: Mapped[bool] = mapped_column(Boolean, default=False)
    __table_args__ = (UniqueConstraint("user_id", "org_id"),
                      CheckConstraint("role in ('viewer','beekeeper','technician','owner')", name="role_known"))


class MembershipApiary(Base):
    __tablename__ = "membership_apiaries"
    membership_id: Mapped[str] = mapped_column(ForeignKey("memberships.id", ondelete="CASCADE"), primary_key=True)
    apiary_id: Mapped[str] = mapped_column(ForeignKey("apiaries.id"), primary_key=True)


class Apiary(Base):
    __tablename__ = "apiaries"
    id: Mapped[str] = pk("api")
    org_id: Mapped[str] = fk("organizations.id", index=True)
    name: Mapped[str]
    timezone: Mapped[str]
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    location_source: Mapped[str | None]  # gps | manual
    # Candidate pre-flight window. Pilot default, adjustable per site.
    baseline_start: Mapped[str] = mapped_column(String(5), default="04:00")
    baseline_minutes: Mapped[int] = mapped_column(Integer, default=30)
    baseline_min_valid: Mapped[int] = mapped_column(Integer, default=20)
    created_at: Mapped[datetime] = created()


class Hive(Base):
    __tablename__ = "hives"
    id: Mapped[str] = pk("hive")
    org_id: Mapped[str] = fk("organizations.id", index=True)
    apiary_id: Mapped[str] = fk("apiaries.id", index=True)
    name: Mapped[str]
    created_at: Mapped[datetime] = created()
    __table_args__ = (UniqueConstraint("apiary_id", "name"),)


class Colony(Base):
    __tablename__ = "colonies"
    id: Mapped[str] = pk("col")
    hive_id: Mapped[str] = fk("hives.id", index=True)
    label: Mapped[str]
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]
    end_reason: Mapped[str | None]
    __table_args__ = (Index("one_current_colony", "hive_id", unique=True, postgresql_where=text("ended_at is null")),)


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # printed on the QR label
    org_id: Mapped[str | None] = fk("organizations.id", nullable=True, index=True)
    # Derived from the protected setup code, never the code itself. Cleared from no API response.
    pairing_key: Mapped[str]
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    firmware: Mapped[str | None]
    boot_id: Mapped[str | None]
    online: Mapped[bool] = mapped_column(Boolean, default=False)
    last_contact_at: Mapped[datetime | None]
    pairing_open_until: Mapped[datetime | None]
    reported_calibration_version: Mapped[int | None]
    reported_tare_version: Mapped[int | None]
    last_status: Mapped[dict | None]
    created_at: Mapped[datetime] = created()


class MqttCredential(Base):
    """Read by the broker. EMQX can query this table directly (see infra/emqx)."""
    __tablename__ = "mqtt_credentials"
    username: Mapped[str] = mapped_column(String(64), primary_key=True)
    salt: Mapped[str]
    password_hash: Mapped[str]  # sha256(salt + password). Passwords are random 256-bit values.
    is_service: Mapped[bool] = mapped_column(Boolean, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = created()


class Installation(Base):
    __tablename__ = "installations"
    id: Mapped[str] = pk("install")
    org_id: Mapped[str] = fk("organizations.id", index=True)
    device_id: Mapped[str] = fk("devices.id", index=True)
    hive_id: Mapped[str] = fk("hives.id", index=True)
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]
    end_reason: Mapped[str | None]
    change_only: Mapped[bool] = mapped_column(Boolean, default=False)
    start_reference_g: Mapped[int | None] = mapped_column(Integer)
    start_reference_at: Mapped[datetime | None]
    # Overlap is prevented by exclusion constraints added in the first migration.


class Calibration(Base):
    __tablename__ = "calibrations"
    id: Mapped[str] = pk("cal")
    device_id: Mapped[str] = fk("devices.id")
    version: Mapped[int] = mapped_column(Integer)
    pairs: Mapped[list | None]
    first_reported_at: Mapped[datetime]
    __table_args__ = (UniqueConstraint("device_id", "version"),)


class Tare(Base):
    """Immutable. The board owns the version number; a later version supersedes an earlier one."""
    __tablename__ = "tares"
    id: Mapped[str] = pk("tare")
    installation_id: Mapped[str] = fk("installations.id", index=True)
    device_id: Mapped[str] = fk("devices.id")
    version: Mapped[int] = mapped_column(Integer)
    mass_g: Mapped[int] = mapped_column(Integer)
    calibration_version: Mapped[int | None] = mapped_column(Integer)
    equipment: Mapped[list] = mapped_column(JSONB, default=list)
    method: Mapped[str] = mapped_column(Text, default="measured")
    range_g: Mapped[int | None] = mapped_column(Integer)
    valid_seconds: Mapped[int | None] = mapped_column(Integer)
    effective_at: Mapped[datetime]
    operator_id: Mapped[str | None] = fk("users.id", nullable=True)
    command_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    created_at: Mapped[datetime] = created()
    __table_args__ = (UniqueConstraint("device_id", "version"),)


class Reading(Base):
    __tablename__ = "readings"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = fk("devices.id")
    installation_id: Mapped[str | None] = fk("installations.id", nullable=True)
    reported_installation_id: Mapped[str | None]
    boot_id: Mapped[str] = mapped_column(String(36))
    seq: Mapped[int] = mapped_column(BigInteger)
    observed_at: Mapped[datetime | None]  # null while the time is uncertain
    time_quality: Mapped[str]  # synced | recovered | uncertain
    received_at: Mapped[datetime]
    uptime_s: Mapped[int] = mapped_column(BigInteger)
    window_s: Mapped[int] = mapped_column(Integer)
    valid_seconds: Mapped[int] = mapped_column(Integer)
    cell_g: Mapped[list] = mapped_column(ARRAY(Integer))
    raw: Mapped[list | None] = mapped_column(ARRAY(BigInteger))
    gross_g: Mapped[int | None] = mapped_column(Integer)
    range_g: Mapped[int | None] = mapped_column(Integer)
    calibration_version: Mapped[int] = mapped_column(Integer)
    tare_version: Mapped[int] = mapped_column(Integer)
    faults: Mapped[list] = mapped_column(ARRAY(Text))
    rssi_dbm: Mapped[int | None] = mapped_column(Integer)
    firmware: Mapped[str]
    __table_args__ = (UniqueConstraint("device_id", "boot_id", "seq"),
                      Index("readings_by_time", "installation_id", "observed_at"),
                      Index("readings_uncertain", "device_id", "boot_id", postgresql_where=text("observed_at is null")))


class BootAnchor(Base):
    """One trusted (uptime, wall clock) pair per boot, used to date records taken before time sync."""
    __tablename__ = "boot_anchors"
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"), primary_key=True)
    boot_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    uptime_s: Mapped[int] = mapped_column(BigInteger)
    observed_at: Mapped[datetime]


class RawMessage(Base):
    """Troubleshooting copy with limited retention. `error` marks quarantined messages."""
    __tablename__ = "raw_messages"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    topic: Mapped[str]
    payload: Mapped[str]
    error: Mapped[str | None]
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Intervention(Base):
    """Never edited in place. A correction inserts a new row and marks the old one replaced."""
    __tablename__ = "interventions"
    id: Mapped[str] = pk("act")
    org_id: Mapped[str] = fk("organizations.id")
    hive_id: Mapped[str] = fk("hives.id", index=True)
    category: Mapped[str]
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime | None]
    mass_known: Mapped[bool] = mapped_column(Boolean)
    mass_delta_g: Mapped[int | None] = mapped_column(Integer)  # signed change to gross, all components
    equipment_delta_g: Mapped[int | None] = mapped_column(Integer)  # dry empty-equipment part of mass_delta_g
    extracted_honey_g: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None]
    source: Mapped[str] = mapped_column(Text, default="dashboard")
    operator_id: Mapped[str] = fk("users.id")
    created_at: Mapped[datetime] = created()
    replaced_by: Mapped[str | None] = fk("interventions.id", nullable=True)
    voided_at: Mapped[datetime | None]
    __table_args__ = (CheckConstraint("mass_known = (mass_delta_g is not null)", name="mass_known_matches"),
                      CheckConstraint("equipment_delta_g is null or mass_known", name="equipment_needs_mass"))


class DailySummary(Base):
    __tablename__ = "daily_summaries"
    installation_id: Mapped[str] = mapped_column(ForeignKey("installations.id"), primary_key=True)
    local_date: Mapped[date] = mapped_column(Date, primary_key=True)
    hive_id: Mapped[str] = fk("hives.id", index=True)
    baseline_g: Mapped[int | None] = mapped_column(Integer)
    baseline_at: Mapped[datetime | None]
    valid_minutes: Mapped[int] = mapped_column(Integer)
    observed_change_g: Mapped[int | None] = mapped_column(Integer)
    external_change_g: Mapped[int | None] = mapped_column(Integer)
    adjusted_change_g: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str]  # ok, or the reason a comparison is withheld
    algorithm: Mapped[str]
    computed_at: Mapped[datetime]


class SummaryDirty(Base):
    __tablename__ = "summary_dirty"
    installation_id: Mapped[str] = mapped_column(ForeignKey("installations.id"), primary_key=True)
    local_date: Mapped[date] = mapped_column(Date, primary_key=True)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[str] = pk("alert")
    org_id: Mapped[str] = fk("organizations.id", index=True)
    hive_id: Mapped[str] = fk("hives.id", index=True)
    device_id: Mapped[str] = fk("devices.id")
    installation_id: Mapped[str] = fk("installations.id")
    rule: Mapped[str]
    severity: Mapped[str]  # critical | warning | info
    evidence: Mapped[dict]
    first_seen: Mapped[datetime]
    last_seen: Mapped[datetime]
    acknowledged_at: Mapped[datetime | None]
    acknowledged_by: Mapped[str | None] = fk("users.id", nullable=True)
    resolved_at: Mapped[datetime | None]
    resolution: Mapped[str | None]  # cleared | confirmed by the beekeeper
    outcome: Mapped[str | None]
    outcome_note: Mapped[str | None]
    __table_args__ = (Index("one_open_alert", "installation_id", "rule", unique=True,
                            postgresql_where=text("resolved_at is null")),)


class Command(Base):
    """Also the transactional outbox: the worker sends rows whose next_attempt_at has passed."""
    __tablename__ = "commands"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    org_id: Mapped[str | None] = fk("organizations.id", nullable=True)
    device_id: Mapped[str] = fk("devices.id", index=True)
    installation_id: Mapped[str | None] = fk("installations.id", nullable=True)
    type: Mapped[str]
    params: Mapped[dict]
    context: Mapped[dict] = mapped_column(JSONB, default=dict)  # server side only, never sent to the board
    requested_by: Mapped[str | None] = fk("users.id", nullable=True)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    state: Mapped[str] = mapped_column(Text, default="pending")
    # pending -> sent -> applied | rejected | expired | unconfirmed (-> applied after reconciliation)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    reason: Mapped[str | None]
    result: Mapped[dict | None]
    __table_args__ = (Index("command_outbox", "next_attempt_at", postgresql_where=text("state in ('pending','sent')")),)


class Claim(Base):
    __tablename__ = "claims"
    id: Mapped[str] = pk("claim")
    device_id: Mapped[str] = fk("devices.id")
    org_id: Mapped[str] = fk("organizations.id")
    user_id: Mapped[str] = fk("users.id")
    hive_id: Mapped[str] = fk("hives.id")
    change_only: Mapped[bool] = mapped_column(Boolean)
    nonce: Mapped[str]
    state: Mapped[str] = mapped_column(Text, default="pending")  # pending | completed | failed
    reason: Mapped[str | None]
    command_id: Mapped[str] = mapped_column(String(36))
    installation_id: Mapped[str | None]
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]


class AuditLog(Base):
    """Append only. A trigger rejects UPDATE and DELETE."""
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    org_id: Mapped[str | None] = mapped_column(String(64), index=True)
    actor_id: Mapped[str | None]
    action: Mapped[str]
    target: Mapped[str]
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    at: Mapped[datetime] = created()


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    at: Mapped[datetime]
    mqtt_connected: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
