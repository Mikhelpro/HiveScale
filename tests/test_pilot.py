"""Pilot acceptance cases that do not need hardware. Numbers refer to contracts/acceptance.md."""
import json
import uuid
from datetime import timedelta

import pytest
from conftest import ROOT, numbers, rows, utc
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from hivescale import cli, validation
from hivescale.config import Settings
from hivescale.contracts import schema_error
from hivescale.db import utcnow
from hivescale.models import (Alert, AuditLog, Command, Device, Installation, MqttCredential, RawMessage, Reading, Tare)
from hivescale.security import new_setup_code
from hivescale.services import alerts, commands, daily

DAY = timedelta(days=1)
MINUTE = timedelta(minutes=1)


# --- telemetry -----------------------------------------------------------------------------------------

def test_05_example_is_stored_once_with_net(farm, db):
    event = json.loads((ROOT / "contracts" / "telemetry.example.json").read_text())
    assert schema_error("telemetry", event) is None
    hive = farm.hive()
    s = farm.scale(hive, since=utc("2026-12-01T00:00:00"), tare_g=18000, device_id="HS-0007", install_id="install-03")
    now = max(utcnow(), utc("2026-12-12T03:01:00"))
    states = [s.publish("telemetry", event, now)[0]["state"] for _ in range(2)]
    assert states == ["stored", "duplicate"]
    assert len(rows(db, Reading, device_id="HS-0007")) == 1
    body = farm.client().get(f"/api/hives/{hive.id}").json()
    assert body["last_valid"]["gross_g"] == 32000 and body["last_valid"]["net_g"] == 14000


def test_06_identity_mismatch_is_refused_without_answer(farm, db):
    s = farm.scale(farm.hive())
    other = farm.scale(farm.hive())
    rec = s.board.record(utcnow(), s.board.boot_id, 1)
    assert s.publish("telemetry", rec, as_topic=other.id) == []
    assert rows(db, Reading, device_id=s.id) == rows(db, Reading, device_id=other.id) == []
    assert "identity_mismatch" in [m.error for m in rows(db, RawMessage)]


def test_06_other_organization_sees_nothing(farm, make_farm):
    hive = farm.hive()
    s = farm.scale(hive, tare_g=5000)
    s.beat()
    s.reading(utcnow())
    stranger = make_farm().client("owner")
    gets = [f"/api/hives/{hive.id}", f"/api/hives/{hive.id}/series", f"/api/hives/{hive.id}/daily", f"/api/hives/{hive.id}/events",
            f"/api/hives/{hive.id}/tares", f"/api/devices/{s.id}/diagnostics", f"/api/apiaries/{farm.apiary.id}/hives",
            *(f"/api/orgs/{farm.org.id}/{p}" for p in ("overview", "alerts", "devices", "members", "apiaries"))]
    for path in gets:
        r = stranger.get(path)
        assert (r.status_code, r.json()) == (404, {"detail": "Not found"}), path
    assert stranger.post(f"/api/hives/{hive.id}/events", json={"category": "inspection"}).status_code == 404
    assert stranger.post(f"/api/devices/{s.id}/tare-preview", json={"installation_id": s.inst.id}).status_code == 404
    assert stranger.post(f"/api/devices/{s.id}/release").status_code == 404
    assert stranger.post(f"/api/devices/{s.id}/move", json={"hive_id": hive.id}).status_code == 404


def test_contradictory_totals_are_rejected(farm, db):
    s = farm.scale(farm.hive())
    for over in ({"cell_g": [1, 2, 3, None], "gross_g": 6}, {"cell_g": [1, 2, 3, 4], "gross_g": 11}, {"valid_seconds": 61}):
        (receipt,), _ = s.reading(utcnow(), **over)
        assert receipt["state"] == "rejected"  # the board may drop it instead of blocking its queue
    assert rows(db, Reading, device_id=s.id) == []


def test_one_bad_message_does_not_lose_the_batch(farm, db):
    from hivescale.services import ingest
    from hivescale.contracts import topic
    s = farm.scale(farm.hive())
    good = [s.board.record(utcnow(), s.board.boot_id, i) for i in range(3)]
    bad = {**good[1], "seq": 99, "uptime_s": 2 ** 70}  # passes the schema, overflows the column
    items = [(topic(s.id, "telemetry"), json.dumps(r).encode(), False, utcnow()) for r in (good[0], bad, good[2])]
    out = ingest.process_batch(db, items)
    db.commit()
    assert [m["seq"] for _, m in out] == [0, 2] and len(rows(db, Reading, device_id=s.id)) == 2


def test_07_missing_support_gives_no_total_and_no_loss_alert(farm, db):
    hive = farm.hive()
    s = farm.scale(hive)
    now = utcnow().replace(second=0, microsecond=0)
    for i in range(40, 0, -1):
        at = now - i * MINUTE
        s.reading(at, cells=[5000, 5000, 5000, None]) if 12 < i < 20 else s.reading(at, gross=20000 if i >= 20 else 18000)
        if i == 13:
            s.beat()
            body = farm.client().get(f"/api/hives/{hive.id}").json()
            assert body["last_reading"]["gross_g"] is None and body["last_reading"]["faults"] == ["C4_NO_DATA"]
            assert body["last_valid"]["gross_g"] == 20000
    assert alerts.rapid_loss(db, s.inst, now) is None
    assert rows(db, Alert, installation_id=s.inst.id, rule="rapid_loss") == []


def test_rapid_loss_is_raised_grouped_and_not_repeated_after_review(farm, db):
    s = farm.scale(farm.hive())
    now = utcnow().replace(second=0, microsecond=0)
    for i in range(40, 0, -1):
        s.reading(now - i * MINUTE, gross=30000 if i > 15 else 27500)
    first = alerts.rapid_loss(db, s.inst, now)
    assert first.evidence["loss_g"] == 2500 and first.severity == "critical"
    step = commands.parse_time(first.evidence["step_at"])
    assert abs(step - (now - 16 * MINUTE)) <= 2 * MINUTE
    assert alerts.rapid_loss(db, s.inst, now + MINUTE).id == first.id
    db.commit()
    c = farm.client("beekeeper")
    assert c.post(f"/api/alerts/{first.id}/ack").json()["acknowledged_by"] == "Beekeeper"
    done = c.post(f"/api/alerts/{first.id}/resolve", json={"outcome": "swarm_observed", "note": "seen on a branch"}).json()
    assert done["outcome"] == "swarm_observed" and done["evidence"]["loss_g"] == 2500
    db.expire_all()
    assert alerts.rapid_loss(db, s.inst, now + MINUTE) is None


def test_short_dip_and_logged_work_are_not_a_loss(farm, db):
    now = utcnow().replace(second=0, microsecond=0)
    dip = farm.scale(farm.hive())
    for i in range(40, 0, -1):
        dip.reading(now - i * MINUTE, gross=30000 if not 4 < i < 9 else 27500)
    assert alerts.rapid_loss(db, dip.inst, now) is None
    hive = farm.hive()
    worked = farm.scale(hive)
    farm.client().post(f"/api/hives/{hive.id}/events", json={"category": "harvest", "started_at": commands.iso(now - 16 * MINUTE)})
    for i in range(40, 0, -1):
        worked.reading(now - i * MINUTE, gross=30000 if i > 15 else 27500)
    assert alerts.rapid_loss(db, worked.inst, now) is None


def test_connection_rules_tell_board_and_sensor_apart(farm, db):
    now = utcnow()

    def open_rules(s, at):
        alerts.evaluate(db, s.inst, db.get(Device, s.id), at)
        db.commit()
        return [a.rule for a in rows(db, Alert, installation_id=s.inst.id) if not a.resolved_at]

    s = farm.scale(farm.hive())
    s.beat()
    s.reading(now)
    assert open_rules(s, now) == []
    s.beat(now + 10 * MINUTE)  # heartbeat continues, measurements stop
    assert open_rules(s, now + 10 * MINUTE) == ["telemetry_missing"]
    assert open_rules(s, now + 30 * MINUTE) == ["board_offline"]
    for k in (40, 41):
        s.beat(now + k * MINUTE)
        s.reading(now + k * MINUTE, cells=[1, 2, 3, None], received=now + k * MINUTE)
    assert open_rules(s, now + 41 * MINUTE) == ["sensor_fault"]


# --- tare ----------------------------------------------------------------------------------------------

def preview(s, c):
    s.beat()
    s.reading(utcnow())
    r = c.post(f"/api/devices/{s.id}/tare-preview", json={"installation_id": s.inst.id})
    assert r.status_code == 202, r.text
    s.sync()
    out = c.get(f"/api/commands/{r.json()['id']}").json()
    assert out["state"] == "applied", out
    return out


def confirm_body(s, p, **over):
    return {"command_id": str(uuid.uuid4()), "preview_command_id": p["id"], "preview_token": p["result"]["preview_token"],
            "installation_id": s.inst.id, "calibration_version": 3, "expected_tare_version": p["result"]["tare_version"],
            "equipment": ["Bottom board", "Brood box", "Lid"], **over}


def test_08_lost_acknowledgement_gives_one_tare(farm, db):
    s, c = farm.scale(farm.hive()), farm.client("technician")
    p = preview(s, c)
    body = confirm_body(s, p)
    s.drop = {"ack"}
    url = f"/api/devices/{s.id}/tare-confirm"
    assert c.post(url, json=body).json()["state"] == "pending"
    s.sync()
    assert c.get(f"/api/commands/{body['command_id']}").json()["state"] == "sent"
    assert c.post(url, json=body).json()["id"] == body["command_id"]  # the user presses again
    s.sync(utcnow() + timedelta(seconds=11))  # the worker resends the same command
    assert s.board.tare["version"] == 1
    s.restart()  # the board keeps tare and results
    s.drop = set()
    s.beat()
    done = c.get(f"/api/commands/{body['command_id']}").json()
    assert (done["state"], done["reason"]) == ("applied", "reconciled_from_status")
    (tare,) = rows(db, Tare, installation_id=s.inst.id)
    assert tare.version == 1 and abs(tare.mass_g - 18000) < 50 and tare.equipment[0] == "Bottom board"
    s.board.on_command(commands.wire(db.get(Command, body["command_id"])), utcnow())
    assert s.outbox[-1][1]["replayed"] is True and s.board.tare["version"] == 1


def test_08_confirm_without_any_answer_is_unconfirmed(farm, db):
    s, c = farm.scale(farm.hive()), farm.client("technician")
    body = confirm_body(s, preview(s, c))
    c.post(f"/api/devices/{s.id}/tare-confirm", json=body)
    s.drop = {"ack"}
    s.sync()
    s.sync(utcnow() + timedelta(seconds=90))
    assert c.get(f"/api/commands/{body['command_id']}").json()["state"] == "unconfirmed"
    assert rows(db, Tare, installation_id=s.inst.id) == []


def test_09_changed_mass_expiry_and_disconnect(farm, db):
    c = farm.client("technician")
    s = farm.scale(farm.hive())
    p = preview(s, c)
    s.board.extra_g = 900
    body = confirm_body(s, p)
    c.post(f"/api/devices/{s.id}/tare-confirm", json=body)
    s.sync()
    assert c.get(f"/api/commands/{body['command_id']}").json()["reason"] == "mass_changed"

    s.board.extra_g = 0
    p = preview(s, c)
    cmd = db.get(Command, p["id"], populate_existing=True)
    cmd.result = {**cmd.result, "expires_at": commands.iso(utcnow() - MINUTE)}
    db.commit()
    r = c.post(f"/api/devices/{s.id}/tare-confirm", json=confirm_body(s, p))
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "preview_expired")

    p = preview(s, c)
    s.publish("status", s.board.last_will())
    r = c.post(f"/api/devices/{s.id}/tare-confirm", json=confirm_body(s, p))
    assert r.json()["detail"]["code"] == "board_offline"

    s.beat()  # online again, but the next command never arrives in time
    body = confirm_body(s, p)
    assert c.post(f"/api/devices/{s.id}/tare-confirm", json=body).status_code == 202
    late = commands.wire(db.get(Command, body["command_id"]))
    s.board.on_command(late, utcnow() + timedelta(minutes=5))
    assert s.outbox[-1][1]["outcome"] == "expired"
    assert s.board.tare["version"] == 0 and rows(db, Tare, installation_id=s.inst.id) == []


def test_09_wrong_token_and_missing_support(farm):
    c, s = farm.client("technician"), farm.scale(farm.hive())
    p = preview(s, c)
    r = c.post(f"/api/devices/{s.id}/tare-confirm", json=confirm_body(s, p, preview_token="guess"))
    assert r.json()["detail"]["code"] == "preview_invalid"
    s.board.missing_cells = {3}
    s.reading(utcnow())
    r = c.post(f"/api/devices/{s.id}/tare-preview", json={"installation_id": s.inst.id})
    assert r.json()["detail"]["code"] == "support_missing"


def test_10_occupied_hive_keeps_empty_mass_unknown(farm):
    hive = farm.hive(colony=True)
    s, c = farm.scale(hive), farm.client("technician")
    s.beat()
    now = utcnow()
    s.reading(now - 5 * MINUTE, gross=31000)
    s.reading(now, gross=31600)
    body = c.get(f"/api/hives/{hive.id}").json()
    assert body["last_valid"]["gross_g"] == 31600 and body["change_since_start_g"] == 600
    assert body["last_valid"]["net_g"] is None and body["empty_equipment_g"] is None
    r = c.post(f"/api/devices/{s.id}/tare-preview", json={"installation_id": s.inst.id})
    assert r.json()["detail"]["code"] == "hive_occupied"


# --- daily change --------------------------------------------------------------------------------------

BASE = utc("2026-11-10T01:00:00")  # 04:00 in Addis Ababa


def baseline(s, day, gross, minutes=25, **over):
    for i in range(minutes):
        s.reading(BASE + day * DAY + i * MINUTE, gross=gross, **over)


def days(db, farm, s):
    daily.process_dirty(db, utcnow(), limit=10_000)
    db.commit()
    return {d["date"]: d for d in farm.client("viewer").get(f"/api/hives/{s.hive.id}/daily?days=366").json()}


def test_11_feed_is_removed_from_the_adjusted_change(farm, db):
    s, c = farm.scale(farm.hive(), since=BASE - DAY, tare_g=18000), farm.client("beekeeper")
    baseline(s, 0, 30500)
    baseline(s, 1, 32000)
    url = f"/api/hives/{s.hive.id}/events"
    act = {"category": "feed", "started_at": commands.iso(BASE + timedelta(hours=9)), "mass_known": True, "mass_delta_g": 1000}
    first = c.post(url, json=act).json()
    d = days(db, farm, s)["2026-11-11"]
    assert (d["observed_change_g"], d["external_change_g"], d["adjusted_change_g"], d["status"]) == (1500, 1000, 500, "ok")
    c.put(f"/api/events/{first['id']}", json={**act, "mass_known": False, "mass_delta_g": None})
    d = days(db, farm, s)["2026-11-11"]
    assert (d["observed_change_g"], d["adjusted_change_g"], d["status"]) == (1500, None, "unknown_intervention")
    history = c.get(url + "?history=true").json()
    assert len(history) == 2 and sum(h["replaced_by"] is not None for h in history) == 1


def test_12_weighed_empty_box_changes_neither_net_nor_adjusted(farm, db):
    s, c = farm.scale(farm.hive(), since=BASE - DAY, tare_g=18000), farm.client("beekeeper")
    baseline(s, 0, 30000)
    baseline(s, 1, 32000)
    c.post(f"/api/hives/{s.hive.id}/events", json={"category": "box_change", "started_at": commands.iso(BASE + timedelta(hours=9)),
                                                   "mass_known": True, "mass_delta_g": 2000, "equipment_delta_g": 2000})
    d = days(db, farm, s)["2026-11-11"]
    assert (d["observed_change_g"], d["adjusted_change_g"]) == (2000, 0)
    from hivescale.services.weights import EquipmentTimeline
    line = EquipmentTimeline(db, s.inst)
    readings = sorted(rows(db, Reading, installation_id=s.inst.id), key=lambda r: r.observed_at)
    assert line.net_g(readings[0]) == line.net_g(readings[-1]) == 12000


def test_comparisons_are_withheld_with_a_reason(farm, db):
    s = farm.scale(farm.hive(), since=BASE - DAY)
    baseline(s, 0, 30000)
    baseline(s, 1, 30100, minutes=12)
    baseline(s, 2, 30200)
    baseline(s, 3, 30300, calibration_version=4)
    d = days(db, farm, s)
    assert [d[f"2026-11-{n}"]["status"] for n in (10, 11, 12, 13)] == [
        "no_previous_baseline", "insufficient_coverage", "no_previous_baseline", "calibration_changed"]
    assert d["2026-11-11"]["valid_minutes"] == 12 and d["2026-11-11"]["baseline_g"] is None


def test_stores_review_needs_three_consecutive_days(farm, db):
    today = daily.local_day(farm.apiary, utcnow())
    newest = daily.window(farm.apiary, today - DAY)[0]
    s = farm.scale(farm.hive(), since=newest - 10 * DAY)
    for back in range(4):
        for i in range(22):
            s.reading(newest - back * DAY + i * MINUTE, gross=25000 + back * 200)
    daily.process_dirty(db, utcnow(), limit=10_000)
    alerts.stores_review(db, s.inst, utcnow())
    (a,) = rows(db, Alert, installation_id=s.inst.id, rule="stores_review")
    assert a.evidence["changes_g"] == [-200, -200, -200]


# --- time, replay and reassignment ---------------------------------------------------------------------

def test_13_replay_keeps_original_owner_and_time(farm, make_farm, db):
    now = utcnow()
    s = farm.scale(farm.hive(), since=now - 10 * DAY)
    buyer = make_farm()
    s.inst.ended_at = now - 2 * DAY
    new = Installation(org_id=buyer.org.id, device_id=s.id, hive_id=buyer.hive().id, started_at=now - 2 * DAY)
    db.add(new)
    db.get(Device, s.id).org_id = buyer.org.id
    db.commit()
    old_id = s.inst.id
    measured = (now - 3 * DAY).replace(microsecond=0)
    for _ in range(2):
        s.reading(measured, seq=1, gross=20000, received=now)
    s.reading(now - DAY, seq=2, received=now)  # board still reports the old installation
    s.reading(now - DAY, seq=3, received=now, installation_id=new.id)
    got = {r.seq: r for r in rows(db, Reading, device_id=s.id)}
    assert len(got) == 3
    assert got[1].installation_id == old_id and got[1].observed_at == measured and got[1].received_at == now
    assert got[2].installation_id is None  # conflicting claim: kept, shown to nobody
    assert got[3].installation_id == new.id


def test_13_old_loss_raises_no_live_alert(farm, db):
    s = farm.scale(farm.hive())
    now = utcnow()
    for i in range(40, 0, -1):
        s.reading(now - timedelta(hours=30) - i * MINUTE, gross=30000 if i > 15 else 26000, received=now)
    assert alerts.rapid_loss(db, s.inst, now) is None


def test_14_undated_records_are_labelled_then_recovered_in_the_same_boot(farm, db):
    hive = farm.hive()
    s = farm.scale(hive)
    now = utcnow().replace(microsecond=0)
    for up in (60, 120):
        s.reading(now, seq=up, uptime_s=up, clock_synced=False, observed_at=None)
    boot = s.board.boot_id
    c = farm.client()
    assert c.get(f"/api/hives/{hive.id}/series").json()["has_undated_readings"] is True
    assert {r.time_quality for r in rows(db, Reading, device_id=s.id)} == {"uncertain"}
    s.restart()  # another boot with the same sequence numbers, still offline
    s.reading(now, seq=60, uptime_s=60, clock_synced=False, observed_at=None)
    assert len(rows(db, Reading, device_id=s.id)) == 3
    s.board.boot_id, second = boot, s.board.boot_id
    s.reading(now, seq=180, uptime_s=180)  # the first boot gets its time
    first = {r.seq: r for r in rows(db, Reading, device_id=s.id, boot_id=boot)}
    assert first[60].observed_at == now - 2 * MINUTE and first[60].time_quality == "recovered"
    assert rows(db, Reading, device_id=s.id, boot_id=second)[0].observed_at is None


def test_implausible_clock_is_not_trusted(farm, db):
    s = farm.scale(farm.hive())
    s.reading(utcnow() + timedelta(hours=3), received=utcnow())
    assert rows(db, Reading, device_id=s.id)[0].time_quality == "uncertain"


def test_retained_and_late_status_do_not_fake_freshness(farm, db):
    s = farm.scale(farm.hive())
    s.publish("status", s.board.status(utcnow()), retained=True)
    device = db.get(Device, s.id, populate_existing=True)
    assert device.last_contact_at is None and not device.online
    old_will = s.board.last_will()
    s.beat()
    s.restart()
    s.beat()
    s.publish("status", old_will)  # will of the earlier boot arrives after the restart
    assert db.get(Device, s.id, populate_existing=True).online


# --- claims --------------------------------------------------------------------------------------------

def do_claim(c, s, hive, code=None, **kw):
    return c.post(f"/api/devices/{s.id}/claim", json={"setup_code": code or s.spec["setup_code"], "hive_id": hive.id, **kw})


def test_15_claim_needs_code_button_and_proof(farm, make_farm, db):
    s, hive, c = farm.scale(), farm.hive(), farm.client("technician")
    s.beat()
    assert do_claim(c, s, hive, new_setup_code()).json()["detail"]["code"] == "setup_code_rejected"
    unknown = c.post("/api/devices/HS-NOPE/claim", json={"setup_code": s.spec["setup_code"], "hive_id": hive.id})
    assert unknown.json()["detail"]["code"] == "setup_code_rejected"
    assert do_claim(c, s, hive).json()["detail"]["code"] == "pairing_closed"
    s.board.pairing_until = utcnow() + MINUTE
    s.beat()
    r = do_claim(c, s, hive)
    assert r.status_code == 202 and s.spec["setup_code"] not in r.text
    rival = make_farm()
    assert do_claim(rival.client(), s, rival.hive()).json()["detail"]["code"] == "claim_in_progress"
    s.sync()
    s.sync()
    done = c.get(f"/api/claims/{r.json()['id']}").json()
    assert done["state"] == "completed" and s.board.installation_id == done["installation_id"]
    assert do_claim(rival.client(), s, rival.hive()).json()["detail"]["code"] == "already_registered"
    assert rows(db, Device, id=s.id)[0].org_id == farm.org.id
    secrets = [s.spec["setup_code"], s.spec["mqtt_password"]]
    logged = json.dumps([[a.action, a.target, a.detail] for a in rows(db, AuditLog)]) + "".join(m.payload for m in rows(db, RawMessage))
    assert not any(x in logged for x in secrets)


def test_15_wrong_proof_and_expired_challenge_fail(farm, db):
    c = farm.client()
    s = farm.scale()
    s.board.pairing_until = utcnow() + MINUTE
    s.beat()
    s.board.spec = {**s.spec, "setup_code": new_setup_code()}  # an impostor board without the right secret
    r = do_claim(c, s, farm.hive())
    s.sync()
    assert c.get(f"/api/claims/{r.json()['id']}").json()["reason"] == "proof_mismatch"
    late = farm.scale()
    late.board.pairing_until = utcnow() + MINUTE
    late.beat()
    r = do_claim(c, late, farm.hive())
    late.sync(utcnow() + timedelta(seconds=130))
    assert c.get(f"/api/claims/{r.json()['id']}").json()["state"] == "failed"
    assert {d.org_id for d in rows(db, Device) if d.id in (s.id, late.id)} == {None}


def test_claim_guessing_is_limited(farm):
    s, hive, c = farm.scale(), farm.hive(), farm.client()
    codes = [do_claim(c, s, hive, new_setup_code()).status_code for _ in range(11)]
    assert codes == [403] * 10 + [429]


def test_move_and_release_close_the_installation(farm, db):
    a, b, c = farm.hive(), farm.hive(), farm.client()
    s = farm.scale(a, tare_g=18000)
    s.beat()
    s.reading(utcnow())
    new = c.post(f"/api/devices/{s.id}/move", json={"hive_id": b.id}).json()["installation_id"]
    s.sync()
    assert s.board.installation_id == new
    s.reading(utcnow() + timedelta(seconds=2))  # wire times have whole seconds
    assert c.get(f"/api/hives/{a.id}").json()["state"] == "no_scale"
    assert c.get(f"/api/hives/{a.id}/series").json()["points"]  # history stays with the first hive
    moved = c.get(f"/api/hives/{b.id}").json()
    assert moved["last_valid"]["gross_g"] and moved["last_valid"]["net_g"] is None  # its tare does not follow the scale
    assert c.post(f"/api/devices/{s.id}/release").status_code == 200
    s.sync()
    assert s.board.installation_id is None and c.get(f"/api/devices/{s.id}/diagnostics").status_code == 404


def test_database_refuses_overlapping_installations(farm, db):
    hive = farm.hive()
    s = farm.scale(hive)
    other = farm.scale()
    db.add(Installation(org_id=farm.org.id, device_id=other.id, hive_id=hive.id, started_at=utcnow()))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    db.add(Installation(org_id=farm.org.id, device_id=s.id, hive_id=farm.hive().id, started_at=utcnow()))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


# --- access and configuration --------------------------------------------------------------------------

def test_roles_and_apiary_scope(farm):
    second = farm.add_apiary("Second")
    here, there = farm.hive(), farm.hive(apiary=second)
    s = farm.scale(here)
    viewer, keeper = farm.client("viewer"), farm.client("beekeeper", apiaries=[farm.apiary])
    assert viewer.post(f"/api/hives/{here.id}/events", json={"category": "inspection"}).status_code == 403
    assert keeper.post(f"/api/hives/{here.id}/events", json={"category": "inspection"}).status_code == 201
    assert keeper.get(f"/api/hives/{there.id}").status_code == 404
    assert keeper.post(f"/api/devices/{s.id}/tare-preview", json={"installation_id": s.inst.id}).status_code == 403
    assert [h["id"] for h in keeper.get(f"/api/orgs/{farm.org.id}/overview").json()["hives"]] == [here.id]
    assert keeper.get(f"/api/orgs/{farm.org.id}/members").status_code == 403


def test_precise_location_is_restricted(farm):
    for client, visible in ((farm.client("viewer"), False), (farm.client("viewer", can_view_location=True), True), (farm.client(), True)):
        (a,) = client.get(f"/api/orgs/{farm.org.id}/apiaries").json()
        assert a["has_location"] and ("location" in a) is visible and a["location_visible"] is visible


def test_session_rules(farm, app):
    from conftest import PASSWORD, Client
    assert Client(app).get("/api/me").status_code == 401
    c = farm.client()
    hive = farm.hive()
    token = c.headers.pop("X-CSRF-Token")
    assert c.post(f"/api/hives/{hive.id}/events", json={"category": "inspection"}).status_code == 403
    c.headers["X-CSRF-Token"] = token
    email = c.get("/api/me").json()["email"]
    c.post("/api/auth/logout")
    assert c.get("/api/me").status_code == 401
    guess = Client(app)
    got = [guess.post("/api/auth/login", json={"email": email, "password": "wrong"}).status_code for _ in range(9)]
    assert got == [401] * 8 + [429]
    assert guess.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 429


def test_last_owner_stays(farm):
    c = farm.client()
    (me,) = c.get(f"/api/orgs/{farm.org.id}/members").json()
    assert c.delete(f"/api/orgs/{farm.org.id}/members/{me['id']}").status_code == 409
    body = {"email": me["email"], "display_name": "x", "role": "viewer"}
    assert c.put(f"/api/orgs/{farm.org.id}/members", json=body).status_code == 409


def test_production_fails_closed():
    ok = dict(_env_file=None, env="production", database_url="postgresql://x/y", public_url="https://hive.example",
              auth_mode="oidc", oidc_issuer="https://id.example", oidc_client_id="a", oidc_client_secret="b",
              mqtt_password="c", mqtt_tls=True)
    assert Settings(**ok).problems("api") == Settings(**ok).problems("worker") == []
    for change in ({"public_url": "http://hive.example"}, {"oidc_client_secret": ""}, {"auth_mode": "none"},
                   {"auth_mode": "password", "public_url": "http://hive.example"}):
        assert Settings(**{**ok, **change}).problems("api"), change
    for change in ({"mqtt_tls": False}, {"mqtt_password": ""}):
        assert Settings(**{**ok, **change}).problems("worker"), change
    with pytest.raises(SystemExit):
        Settings(**{**ok, "public_url": "http://hive.example"}).require("api")
    # The owner chose email and password for the prototype: allowed in production, over https only.
    assert Settings(**{**ok, "auth_mode": "password", "oidc_client_secret": ""}).problems("api") == []


def test_reset_refuses_other_databases(monkeypatch):
    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None, env="production"))
    with pytest.raises(SystemExit, match="Refusing"):
        cli.reset_demo()


def test_audit_log_is_append_only(db):
    for sql in ("update audit_log set action='x'", "delete from audit_log"):
        with pytest.raises(DBAPIError, match="append only"):
            db.execute(text(sql))
        db.rollback()


def test_schemas_match_the_database_after_migration(db):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from hivescale.models import Base
    assert compare_metadata(MigrationContext.configure(db.connection()), Base.metadata) == []


def test_alert_list_uses_the_apiary_time_zone(farm, db):
    c, hive = farm.client(), farm.hive()
    farm.apiary.timezone = "Africa/Nairobi"
    db.commit()
    s = farm.scale(hive)
    now = utcnow()
    for m in range(8, 0, -1):
        s.beat(now - timedelta(minutes=m))
        s.reading(now - timedelta(minutes=m), cells=[4500, 4500, None, 4500])
    alerts.evaluate_all(db, now)
    db.commit()
    listed = c.get(f"/api/orgs/{farm.org.id}/alerts").json()
    assert listed and {a["timezone"] for a in listed} == {"Africa/Nairobi"}


def test_validation_report_compares_reference_masses(farm, db, tmp_path):
    s = farm.scale(farm.hive())
    start = utcnow().replace(second=0, microsecond=0) - timedelta(hours=3)
    plan = [("center", 0, 40), ("center", 10000, 10060), ("center", 10000, 10100), ("left_rear", 10000, 10240), ("fixed", 10000, 10050)]
    lines, at = ["start,end,position,reference_g"], start
    for position, reference, shown in plan:
        end = at + timedelta(minutes=3)
        lines.append(f"{at.isoformat()},{end.isoformat()},{position},{reference}")
        for k in range(1, 4):
            s.reading(at + timedelta(minutes=k), gross=shown)
        at = end
    path = tmp_path / "placements.csv"
    path.write_text("\n".join(lines), "utf-8")
    out = validation.report(db, s.id, validation.load(path))
    assert out["zero_g"] == 40
    assert out["placements"] == [{"reference_g": 10000, "position": "center", "placements": 2, "error_g": 40, "repeatability_g": 20},
                                 {"reference_g": 10000, "position": "left_rear", "placements": 1, "error_g": 200, "repeatability_g": None}]
    assert out["corner_spread_g"] == 160 and out["fixed"][0]["error_g"] == 10
    assert "left_front" in out["still_missing"] and "fixed load for 24 hours" in out["still_missing"]


def test_board_identity_can_be_replaced_without_losing_its_hive(db, capsys):
    device = f"HS-R{next(numbers):04d}"
    args = ["provision-device", device, "--serial-file", "-", "--broker", "abc.ala.emqxsl.com:8883"]
    cli.main(args)
    first = capsys.readouterr().out
    line = json.loads(first[first.index("HIVESCALE {") + 10:])
    assert line["host"] == "abc.ala.emqxsl.com" and "BEGIN CERTIFICATE" in line["ca"]
    key, password = db.get(Device, device).pairing_key, db.get(MqttCredential, device).password_hash
    with pytest.raises(SystemExit, match="already exists"):
        cli.main(args)
    cli.main(args + ["--replace"])
    db.expire_all()
    assert db.get(Device, device).pairing_key != key and db.get(MqttCredential, device).password_hash != password
    with pytest.raises(SystemExit, match="no such device"):
        cli.main(["provision-device", "HS-NONE", "--replace"])


def test_phone_can_install_the_dashboard(app):
    from fastapi.testclient import TestClient
    client = TestClient(app)
    manifest = client.get("/manifest.webmanifest").json()
    for icon in manifest["icons"]:
        assert client.get(icon["src"]).content.startswith(b"\x89PNG")
    assert client.get("/.env").text.startswith("<!doctype html>")


@pytest.mark.parametrize("ip, ok", [("192.168.1.20", True), ("10.0.0.4", True), ("172.20.0.2", True), ("196.0.0.1", False),
                                    ("8.8.8.8", False), ("0.0.0.0", False), ("127.0.0.1", False)])
def test_home_trial_never_listens_on_a_public_address(monkeypatch, ip, ok):
    import dev
    monkeypatch.setenv("HIVESCALE_LAN_ADDRESS", ip)
    if ok:
        assert dev.lan_address() == ip
    else:
        with pytest.raises(SystemExit, match="open to the internet"):
            dev.lan_address()


def test_owner_hands_out_passwords_only_for_their_own_people(farm, app):
    from conftest import Client
    owner = farm.client()
    added = owner.put(f"/api/orgs/{farm.org.id}/members", json={"email": f"new{farm.n}@example.org", "display_name": "New",
                                                                  "role": "viewer"}).json()
    temporary = added["temporary_password"]
    person = Client(app)
    assert person.post("/api/auth/login", json={"email": f"new{farm.n}@example.org", "password": temporary}).status_code == 200
    person.headers["X-CSRF-Token"] = person.get("/api/me").json()["csrf"]
    assert person.post("/api/auth/password", json={"current": "wrong-password", "new": "x" * 12}).status_code == 401
    assert person.post("/api/auth/password", json={"current": temporary, "new": "short"}).status_code == 422
    assert person.post("/api/auth/password", json={"current": temporary, "new": "a-new-long-one"}).status_code == 200
    # Changing access later never shows a password again.
    again = owner.put(f"/api/orgs/{farm.org.id}/members", json={"email": f"new{farm.n}@example.org", "display_name": "New",
                                                                  "role": "beekeeper"}).json()
    assert "temporary_password" not in again
    reset = owner.post(f"/api/orgs/{farm.org.id}/members/{added['id']}/password").json()["temporary_password"]
    assert person.get("/api/me").status_code == 401  # the old session ended
    assert Client(app).post("/api/auth/login", json={"email": f"new{farm.n}@example.org", "password": reset}).status_code == 200
    # A person who also belongs to another organization cannot be taken over from here.
    other = type(farm)(farm.db, app)
    shared = other.client().put(f"/api/orgs/{other.org.id}/members", json={"email": f"new{farm.n}@example.org",
                                                                            "display_name": "New", "role": "owner"})
    assert shared.status_code == 200 and "temporary_password" not in shared.json()
    assert owner.post(f"/api/orgs/{farm.org.id}/members/{added['id']}/password").status_code == 409
    assert other.client().post(f"/api/orgs/{farm.org.id}/members/{added['id']}/password").status_code in (403, 404)


def test_free_host_runs_migrations_worker_and_api_in_one_service():
    from hivescale import serve
    yaml = (ROOT / "infra" / "render.yaml").read_text()
    assert "type: worker" not in yaml and "preDeployCommand" not in yaml and yaml.count("plan: free") == 2
    assert 'CMD ["hivescale-serve"]' in (ROOT / "infra" / "Dockerfile").read_text()
    assert callable(serve.keep_worker)
