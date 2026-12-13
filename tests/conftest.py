"""Tests run against the separate hivescale_test database of the local PostgreSQL cluster."""
import itertools
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import dev  # noqa: E402

for key, value in dev.load_env().items():
    os.environ.setdefault(key, value)
url = os.environ["HIVESCALE_DATABASE_URL"]
if not url.endswith("_test"):
    os.environ["HIVESCALE_DATABASE_URL"] = url.rsplit("/", 1)[0] + "/hivescale_test"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from hivescale import cli  # noqa: E402
from hivescale.contracts import schema_error, topic  # noqa: E402
from hivescale.db import new_session, utcnow  # noqa: E402
from hivescale.main import create_app  # noqa: E402
from hivescale.models import (Apiary, Colony, Device, Hive, Installation, Membership, MembershipApiary, Organization, Tare,  # noqa: E402
                              User)
from hivescale.routers import auth, devices  # noqa: E402
from hivescale.security import hash_password  # noqa: E402
from hivescale.services import commands, ingest  # noqa: E402
from hivescale_sim.board import Board  # noqa: E402

PASSWORD = "only-used-in-tests-1"
HASHED = hash_password(PASSWORD)
numbers = itertools.count(1)


@pytest.fixture(scope="session", autouse=True)
def database():
    cli.reset_demo()


@pytest.fixture(scope="session")
def app():
    return create_app()


@pytest.fixture(autouse=True)
def fresh_limits():
    auth.logins.hits.clear()
    devices.claim_failures.hits.clear()


@pytest.fixture
def db():
    with new_session() as session:
        yield session


class Client(TestClient):
    """Signed-in browser session, including the CSRF header the dashboard sends."""

    def sign_in(self, email):
        assert self.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
        self.headers["X-CSRF-Token"] = self.get("/api/me").json()["csrf"]
        return self


class Farm:
    """One organization with one apiary, plus helpers that play board and worker in process."""

    def __init__(self, db, app):
        self.db, self.app, self.n = db, app, next(numbers)
        self.org = Organization(name=f"Org {self.n}")
        db.add(self.org)
        db.flush()
        self.apiary = self.add_apiary("Main")
        db.commit()

    def add_apiary(self, name):
        a = Apiary(org_id=self.org.id, name=name, timezone="Africa/Addis_Ababa", latitude=1.5, longitude=2.5, location_source="manual")
        self.db.add(a)
        self.db.commit()
        return a

    def client(self, role="owner", apiaries=None, **kw) -> Client:
        email = f"{role}{next(numbers)}@test.example"
        user = User(email=email, display_name=role.title(), password_hash=HASHED)
        self.db.add(user)
        self.db.flush()
        m = Membership(user_id=user.id, org_id=self.org.id, role=role, all_apiaries=apiaries is None, **kw)
        self.db.add(m)
        self.db.flush()
        for a in apiaries or []:
            self.db.add(MembershipApiary(membership_id=m.id, apiary_id=a.id))
        self.db.commit()
        return Client(self.app).sign_in(email)

    def hive(self, name=None, apiary=None, colony=False) -> Hive:
        h = Hive(org_id=self.org.id, apiary_id=(apiary or self.apiary).id, name=name or f"H{next(numbers)}")
        self.db.add(h)
        self.db.flush()
        if colony:
            self.db.add(Colony(hive_id=h.id, label="Colony", started_at=utcnow() - timedelta(days=90)))
        self.db.commit()
        return h

    def scale(self, hive=None, since=None, tare_g=None, device_id=None, install_id=None, **spec) -> "Scale":
        since = since or utcnow() - timedelta(days=60)
        device_id = device_id or f"HS-{next(numbers):06d}"
        password, code = cli.provision(self.db, device_id, synthetic=True)
        inst = None
        if hive:
            self.db.get(Device, device_id).org_id = self.org.id
            inst = Installation(org_id=self.org.id, device_id=device_id, hive_id=hive.id, started_at=since)
            if install_id:
                inst.id = install_id
            self.db.add(inst)
            self.db.flush()
            if tare_g is not None:
                self.db.add(Tare(installation_id=inst.id, device_id=device_id, version=1, mass_g=tare_g, equipment=["Box"],
                                 calibration_version=3, effective_at=since))
        self.db.commit()
        full = {"device_id": device_id, "mqtt_password": password, "setup_code": code, "installation_id": inst and inst.id,
                "profile": "empty", "empty_g": 0, "contents_g": 18000, "slope_g_day": 0, "masses": [], "start": commands.iso(since),
                "calibration": {"version": 3, "pairs": [[10000, 12000], [10000, -13000], [10000, 14500], [10000, 11200]]},
                "tare": {"version": 1 if tare_g is not None else 0, "mass_g": tare_g}, "tare_seconds": 0, **spec}
        return Scale(self.db, full, hive, inst)


class Scale:
    """A simulated board wired straight to the worker's ingestion code, with controllable faults."""

    def __init__(self, db, spec, hive, inst):
        self.db, self.spec, self.hive, self.inst = db, spec, hive, inst
        self.outbox, self.drop = [], set()
        self.board = Board(spec, lambda suffix, p: self.outbox.append((suffix, p)), utcnow())
        self.id = spec["device_id"]

    def restart(self):
        state = json.loads(json.dumps(self.board.state()))
        self.board = Board(self.spec, lambda suffix, p: self.outbox.append((suffix, p)), utcnow(), state)

    def publish(self, suffix, payload, now=None, retained=False, as_topic=None):
        self.db.expire_all()  # the worker opens a new session per batch
        out = ingest.process_batch(self.db, [(topic(as_topic or self.id, suffix), json.dumps(payload).encode(), retained, now or utcnow())])
        self.db.commit()
        for t, message in out:
            assert schema_error("receipt", message) is None
        return [m for _, m in out]

    def beat(self, now=None):
        self.publish("status", self.board.status(now or utcnow()), now)

    def sync(self, now=None):
        """One round: deliver commands to the board, then everything the board wants to say."""
        now = now or utcnow()
        for cmd in commands.due(self.db, now):
            message = commands.wire(cmd)
            assert schema_error("command", message) is None
            if cmd.device_id == self.id and "command" not in self.drop:
                self.board.on_command(message, now)
        self.db.commit()
        self.board.tick(now)
        self.flush(now)

    def flush(self, now=None):
        out, self.outbox = self.outbox, []
        for suffix, payload in out:
            assert schema_error(suffix, payload) is None, schema_error(suffix, payload)
            if suffix not in self.drop:
                for receipt in self.publish(suffix, payload, now):
                    if "receipt" not in self.drop:
                        self.board.on_receipt(receipt)

    def reading(self, at, gross=None, cells=None, seq=None, received=None, **over):
        """Publish one record measured at `at`."""
        rec = self.board.record(at, self.board.boot_id, seq if seq is not None else next(numbers))
        if gross is not None:
            cells = [gross // 4] * 3 + [gross - 3 * (gross // 4)]
        if cells is not None:
            whole = None not in cells
            rec.update(cell_g=cells, gross_g=sum(cells) if whole else None, range_g=20 if whole else None,
                       faults=[f"C{i + 1}_NO_DATA" for i, c in enumerate(cells) if c is None])
        rec.update(over)
        return self.publish("telemetry", rec, received or max(at, utcnow()) if received is None else received), rec


@pytest.fixture
def farm(db, app):
    return Farm(db, app)


@pytest.fixture
def make_farm(db, app):
    return lambda: Farm(db, app)


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def rows(db, model, **where):
    db.expire_all()
    q = select(model)
    for k, v in where.items():
        q = q.where(getattr(model, k) == v)
    return db.scalars(q).all()
