"""Synthetic demo data: accounts, hives, tares and recorded actions. Measurements are not inserted here.
They arrive through the broker from tools/simulator, like those of a real board."""
import json
import os
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from .cli import provision, service_credential
from .config import ROOT, get_settings
from .db import new_session, utcnow
from .models import (Apiary, Calibration, Colony, Device, Hive, Installation, Intervention, Membership, MembershipApiary,
                     Organization, Tare, User)
from .security import hash_password

SCENARIO = ROOT / ".local" / "simulator.json"
EQUIPMENT = ["Bottom board", "Brood box", "10 frames", "Inner cover", "Lid"]
# hive, profile, empty equipment g, contents g, slope g/day. A None tare means an occupied hive in change-only mode.
HIVES = [
    ("Upper terrace", [("T-01", "healthy", 17400, 14100, 20), ("T-02", "gaining", 18250, 11800, 260), ("T-03", "gaining", 17900, 16500, 340),
                       ("T-04", "declining", 18100, 9800, -190), ("T-05", "sudden_loss", 17650, 18900, 90), ("T-06", "healthy", 18000, 13200, 0),
                       ("T-07", "healthy", 18000, 14000, 40), ("T-08", "broken_cell", 17800, 12400, 50)]),
    ("Garden row", [("G-01", "offline", 18300, 13900, 30), ("G-02", "healthy", None, 12100, 25), ("G-03", "gaining", 17500, 10700, 210),
                    ("G-04", "empty", 0, 18120, 0), ("G-05", "declining", 18400, 8600, -150), ("G-06", "healthy", 17700, 15300, 10)]),
    ("Lake side", [("L-01", "healthy", 18100, 12800, 15), ("L-02", "gaining", 17950, 14600, 300), ("L-03", "offline", 18000, 11900, 0),
                   ("L-04", "declining", 17850, 9100, -170), ("L-05", "broken_cell", 18200, 13300, 20), ("L-06", "healthy", None, 15800, 30)]),
]


def seed(days: int):
    s = get_settings()
    password = os.environ.get("HIVESCALE_DEMO_PASSWORD") or ""
    if s.production or len(password) < 12:
        raise SystemExit("The demo needs HIVESCALE_ENV=development and HIVESCALE_DEMO_PASSWORD (12 characters or more)")
    now = utcnow()
    zone = ZoneInfo("Africa/Addis_Ababa")
    start = now - timedelta(days=days)

    def local(days_ago: int, hour: int, minute=0) -> datetime:
        day = now.astimezone(zone).date() - timedelta(days=days_ago)
        return datetime.combine(day, time(hour, minute), zone).astimezone(timezone.utc)

    with new_session() as db:
        if db.scalar(select(Organization.id).limit(1)):
            raise SystemExit("The database is not empty. Run reset-demo first.")
        service_credential(db)
        addis, lake = Organization(name="Addis Demo Apiaries", synthetic=True), Organization(name="Bahir Dar Demo Co-op", synthetic=True)
        db.add_all([addis, lake])
        db.flush()
        hashed = hash_password(password)

        def person(email, name, org, role, **kw):
            user = User(email=email, display_name=name, password_hash=hashed)
            db.add(user)
            db.flush()
            m = Membership(user_id=user.id, org_id=org.id, role=role, **kw)
            db.add(m)
            db.flush()
            return user, m

        owner, _ = person("owner@addis.example", "Demo Owner", addis, "owner")
        person("tech@addis.example", "Demo Technician", addis, "technician", can_view_location=True)
        _, keeper = person("keeper@addis.example", "Demo Beekeeper", addis, "beekeeper", all_apiaries=False)
        person("viewer@addis.example", "Demo Viewer", addis, "viewer")
        other, _ = person("owner@bahirdar.example", "Demo Lake Owner", lake, "owner")

        boards, number = [], 0
        for (apiary_name, hives), org, user in zip(HIVES, (addis, addis, lake), (owner, owner, other)):
            # Invented coordinates, not a real site.
            apiary = Apiary(org_id=org.id, name=apiary_name, timezone=s.default_timezone, latitude=1.0 + number / 100,
                            longitude=2.0 + number / 100, location_source="manual")
            db.add(apiary)
            db.flush()
            if apiary_name == "Upper terrace":
                db.add(MembershipApiary(membership_id=keeper.id, apiary_id=apiary.id))
            for name, profile, empty, contents, slope in hives:
                number += 1
                device_id = f"HS-{number:04d}"
                mqtt, code = provision(db, device_id, synthetic=True)
                device = db.get(Device, device_id)
                device.org_id = org.id
                hive = Hive(org_id=org.id, apiary_id=apiary.id, name=name)
                db.add(hive)
                db.flush()
                inst = Installation(org_id=org.id, device_id=device_id, hive_id=hive.id, started_at=start - timedelta(hours=1),
                                    change_only=empty is None)
                if device_id == "HS-0007":
                    inst.id = "install-03"  # matches contracts/telemetry.example.json
                db.add(inst)
                db.flush()
                cal = 3
                pairs = [[8000 + 431 * number + 97 * i, (-1 if i == 1 else 1) * (11200 + 310 * i + 7 * number)] for i in range(4)]
                db.add(Calibration(device_id=device_id, version=cal, pairs=pairs, first_reported_at=start))
                tare = 0
                if empty:
                    tare = 1
                    db.add(Tare(installation_id=inst.id, device_id=device_id, version=1, mass_g=empty, calibration_version=cal,
                                equipment=EQUIPMENT, range_g=14, valid_seconds=60, effective_at=start - timedelta(minutes=50),
                                operator_id=user.id))
                if profile != "empty":
                    db.add(Colony(hive_id=hive.id, label=f"Colony {name}", started_at=start - timedelta(minutes=45)))
                masses = []

                def act(when, category, grams, **kw):
                    if when > start:
                        db.add(Intervention(org_id=org.id, hive_id=hive.id, operator_id=user.id, category=category, started_at=when,
                                            ended_at=when, mass_known=grams is not None, mass_delta_g=grams, source="demo seed", **kw))
                        masses.append([when.isoformat(), grams or 0])

                if name == "T-01":
                    act(local(3, 15), "feed", 1000, notes="Synthetic: 1.00 kg feed")
                if name == "T-03":
                    act(local(5, 11), "box_change", 2000, equipment_delta_g=2000, notes="Synthetic: empty super added, weighed dry")
                if name == "T-06":
                    act(local(2, 10), "inspection", None, notes="Synthetic: routine inspection")
                if name == "L-02":
                    act(local(4, 16), "harvest", -3200, extracted_honey_g=2100, notes="Synthetic: combs removed, honey weighed after extraction")
                boards.append({"device_id": device_id, "mqtt_password": mqtt, "setup_code": code, "installation_id": inst.id, "profile": profile,
                               "empty_g": empty if empty is not None else 17800, "contents_g": contents, "slope_g_day": slope,
                               "calibration": {"version": cal, "pairs": pairs}, "tare": {"version": tare, "mass_g": empty or None},
                               "masses": masses, "start": start.isoformat()})
        # One spare scale for the registration demo.
        mqtt, code = provision(db, "HS-0021", synthetic=True)
        db.flush()
        boards.append({"device_id": "HS-0021", "mqtt_password": mqtt, "setup_code": code, "installation_id": None, "profile": "empty",
                       "empty_g": 0, "contents_g": 17300, "slope_g_day": 0, "tare": {"version": 0, "mass_g": None}, "masses": [],
                       "calibration": {"version": 1, "pairs": [[9000, 11900], [9100, -12100], [8800, 12050], [9050, 11800]]},
                       "start": now.isoformat()})
        db.commit()
    SCENARIO.parent.mkdir(exist_ok=True)
    SCENARIO.write_text(json.dumps({"synthetic": True, "seeded_at": now.isoformat(), "timezone": s.default_timezone, "boards": boards}, indent=1), "utf-8")
    (SCENARIO.parent / "simulator-state.json").unlink(missing_ok=True)
    print(f"Seeded 2 synthetic organizations, 20 hives and 1 spare scale (HS-0021, setup code {code}).")
