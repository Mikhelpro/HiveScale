"""Real MQTT traffic: local broker with TLS, per-board credentials, topic permissions and the real worker."""
import json
import os
import socket
import ssl
import threading
import time
import uuid

import dev
import paho.mqtt.client as mqtt
import pytest
from conftest import rows

from hivescale import cli
from hivescale.config import get_settings
from hivescale.contracts import topic
from hivescale.db import new_session, utcnow
from hivescale.models import Device, Reading
from hivescale_worker.main import Worker


def wait(check, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := check():
            return result
        time.sleep(0.1)
    raise AssertionError("timed out")


@pytest.fixture(scope="module")
def broker():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with new_session() as db:
        cli.service_credential(db)
        db.commit()
    proc = dev.broker({**os.environ, "HIVESCALE_MQTT_PORT": str(port)})

    def up():
        with socket.socket() as s:
            return s.connect_ex(("127.0.0.1", port)) == 0
    wait(up)
    yield get_settings().model_copy(update={"mqtt_port": port})
    proc.terminate()
    proc.wait(10)


@pytest.fixture
def worker(broker):
    running = []

    def start():
        w = Worker(broker, "worker-test")
        t = threading.Thread(target=w.run, daemon=True)
        t.start()
        wait(w.client.is_connected)
        running.append((w, t))

        def stop():
            w.stop.set()
            t.join(20)
        return stop
    yield start
    for w, t in running:
        w.stop.set()
        t.join(20)


class Peer:
    def __init__(self, settings, username, password, client_id=None, ca=True, will=None):
        self.got, self.reasons, self.subscribed = [], [], []
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id or username)
        c.username_pw_set(username, password)
        c.tls_set(ca_certs=settings.mqtt_ca_file if ca else None, cert_reqs=ssl.CERT_REQUIRED)
        c.on_connect = lambda _c, _u, _f, reason, _p: self.reasons.append(reason)
        c.on_message = lambda _c, _u, m: self.got.append((m.topic, json.loads(m.payload), m.retain))
        c.on_subscribe = lambda _c, _u, _m, codes, _p: self.subscribed.extend(codes)
        if will:
            c.will_set(*will)
        c.connect(settings.mqtt_host, settings.mqtt_port)
        c.loop_start()
        self.c = c

    def connected(self):
        wait(lambda: self.reasons)
        return not self.reasons[0].is_failure

    def close(self):
        self.c.disconnect()
        self.c.loop_stop()


def test_untrusted_certificate_is_refused(broker, farm):
    s = farm.scale(farm.hive())
    with pytest.raises(ssl.SSLCertVerificationError):
        Peer(broker, s.id, s.spec["mqtt_password"], ca=False)


def test_identity_and_topic_directions(broker, farm, worker, db):
    worker()
    a, b = farm.scale(farm.hive()), farm.scale(farm.hive())
    wrong = Peer(broker, a.id, "not-the-password")
    assert not wrong.connected()
    wrong.close()
    stolen = Peer(broker, a.id, a.spec["mqtt_password"], client_id=b.id)
    assert not stolen.connected()
    stolen.close()
    spy = Peer(broker, b.id, b.spec["mqtt_password"])
    assert spy.connected()
    filters = [topic(a.id, "command"), topic(a.id, "telemetry"), "hivescale/v1/devices/+/telemetry", "#", topic(b.id, "telemetry"), topic(b.id, "command")]
    spy.c.subscribe([(f, 1) for f in filters])
    wait(lambda: len(spy.subscribed) == len(filters))
    assert [c.is_failure for c in spy.subscribed] == [True] * 5 + [False]
    # A board publishing under another board's topic, then a command to itself: both denied.
    for t in (topic(a.id, "telemetry"), topic(b.id, "command")):
        spy.c.publish(t, json.dumps(a.board.record(utcnow(), a.board.boot_id, 5)), qos=1)
        time.sleep(0.5)
    spy.close()
    good = Peer(broker, a.id, a.spec["mqtt_password"])
    assert good.connected()
    good.c.publish(topic(a.id, "telemetry"), json.dumps(a.board.record(utcnow(), a.board.boot_id, 6)), qos=1)
    wait(lambda: rows(db, Reading, device_id=a.id))
    assert [r.seq for r in rows(db, Reading, device_id=a.id)] == [6]
    assert not [g for g in spy.got if g[0] == topic(b.id, "command")]
    good.close()


def test_receipt_follows_commit_and_survives_worker_restart(broker, farm, worker, db):
    s = farm.scale(farm.hive())
    stop = worker()
    board = Peer(broker, s.id, s.spec["mqtt_password"])
    assert board.connected()
    board.c.subscribe(topic(s.id, "receipt"), 1)
    wait(lambda: board.subscribed)

    def send(seq):
        board.c.publish(topic(s.id, "telemetry"), json.dumps(s.board.record(utcnow(), s.board.boot_id, seq)), qos=1)

    def receipts(seq):
        return [p["state"] for _, p, _ in board.got if p["seq"] == seq]

    send(1)
    wait(lambda: receipts(1) == ["stored"])
    assert len(rows(db, Reading, device_id=s.id)) == 1
    stop()
    send(2)  # the broker accepts it, but nothing is stored yet, so no receipt may exist
    time.sleep(1)
    assert receipts(2) == [] and len(rows(db, Reading, device_id=s.id)) == 1
    worker()
    wait(lambda: receipts(2) == ["stored"])
    send(2)
    wait(lambda: receipts(2) == ["stored", "duplicate"])
    assert len(rows(db, Reading, device_id=s.id)) == 2
    board.close()


def test_tare_through_api_and_broker(broker, farm, worker, db):
    """Browser API -> outbox -> broker -> board -> broker -> worker -> API."""
    worker()
    s, c = farm.scale(farm.hive()), farm.client("technician")
    peer = Peer(broker, s.id, s.spec["mqtt_password"], will=(topic(s.id, "status"), json.dumps(s.board.last_will()), 1, True))
    assert peer.connected()
    peer.c.subscribe([(topic(s.id, "command"), 1), (topic(s.id, "receipt"), 1)])
    s.board.send = lambda suffix, p: peer.c.publish(topic(s.id, suffix), json.dumps(p), qos=1, retain=suffix == "status")

    def on_message(_c, _u, m):
        if m.topic.endswith("command"):
            assert not m.retain
            s.board.on_command(json.loads(m.payload), utcnow())
            s.board.tick(utcnow())
    peer.c.on_message = on_message
    s.board.send("status", s.board.status(utcnow()))
    s.board.send("telemetry", s.board.record(utcnow(), s.board.boot_id, 1))
    url = f"/api/devices/{s.id}"
    wait(lambda: c.get(f"/api/hives/{s.hive.id}").json()["state"] == "ok")

    def result(command_id):
        out = c.get(f"/api/commands/{command_id}").json()
        return out if out["state"] not in ("pending", "sent") else None

    p = wait(lambda r=c.post(url + "/tare-preview", json={"installation_id": s.inst.id}).json(): result(r["id"]))
    assert p["state"] == "applied"
    body = {"command_id": str(uuid.uuid4()), "preview_command_id": p["id"], "preview_token": p["result"]["preview_token"],
            "installation_id": s.inst.id, "calibration_version": 3, "expected_tare_version": 0, "equipment": ["Empty hive"]}
    assert c.post(url + "/tare-confirm", json=body).status_code == 202
    done = wait(lambda: result(body["command_id"]))
    assert done["state"] == "applied" and done["result"]["tare_version"] == 1
    s.board.send("telemetry", s.board.record(utcnow(), s.board.boot_id, 2))
    net = wait(lambda: [n for n in [c.get(f"/api/hives/{s.hive.id}").json()["last_valid"]["net_g"]] if n is not None])
    assert abs(net[0]) < 100
    # Cut the connection without a goodbye: the last will marks the board offline.
    peer.c._sock_close()
    peer.c.loop_stop()
    wait(lambda: not rows(db, Device, id=s.id)[0].online)
