"""Long-running MQTT worker.

One thread owns the database. The paho network thread only fills a bounded queue. A message is
acknowledged to the broker, and a durable receipt is sent to the board, only after the commit."""
import json
import logging
import os
import queue
import signal
import ssl
import threading
import time

import paho.mqtt.client as mqtt
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from hivescale.config import Settings, get_settings
from hivescale.contracts import topic
from hivescale.db import new_session, utcnow
from hivescale.models import WorkerHeartbeat
from hivescale.services import alerts, commands, daily, ingest

log = logging.getLogger("hivescale.worker")
BATCH = 200


class Worker:
    def __init__(self, settings: Settings, client_id: str | None = None):
        self.s = settings
        self.inbox: queue.Queue = queue.Queue(maxsize=5000)
        self.stop = threading.Event()
        self.counts = {"messages": 0}
        # A persistent session lets the broker hold telemetry while the worker restarts.
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id or "hivescale-worker",
                        clean_session=False, manual_ack=True)
        c.username_pw_set(settings.mqtt_username, settings.mqtt_password)
        if settings.mqtt_tls:
            c.tls_set(ca_certs=settings.mqtt_ca_file or None, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
        c.reconnect_delay_set(1, 60)
        c.max_inflight_messages_set(200)
        c.on_connect, c.on_disconnect, c.on_message = self._connected, self._disconnected, self._message
        self.client = c

    def _connected(self, client, _u, _f, reason, _p):
        if reason.is_failure:
            log.error("broker refused the worker: %s", reason)
            return
        client.subscribe([(topic("+", suffix), 1) for suffix in ("telemetry", "status", "ack")])
        log.info("connected to broker")

    def _disconnected(self, _c, _u, _f, reason, _p):
        log.warning("disconnected from broker: %s", reason)

    def _message(self, _c, _u, msg):
        while not self.stop.is_set():  # blocking here applies back-pressure to the broker
            try:
                return self.inbox.put((msg.topic, msg.payload, msg.retain, msg.mid, msg.qos, utcnow()), timeout=1)
            except queue.Full:
                continue

    def _batch(self, wait: float):
        items = []
        try:
            items.append(self.inbox.get(timeout=wait))
            while len(items) < BATCH:
                items.append(self.inbox.get_nowait())
        except queue.Empty:
            pass
        return items

    def _ingest(self, items):
        while not self.stop.is_set():
            try:
                with new_session() as db:
                    out = ingest.process_batch(db, [(t, body, retained, at) for t, body, retained, _m, _q, at in items])
                    db.commit()
            except SQLAlchemyError:
                log.exception("database unavailable, keeping %d messages", len(items))
                self.stop.wait(3)
                continue
            for t, payload in out:
                self.client.publish(t, json.dumps(payload, separators=(",", ":")), qos=1, retain=False)
            for *_, mid, qos, _at in items:
                self.client.ack(mid, qos)
            self.counts["messages"] += len(items)
            return

    def _send_commands(self):
        with new_session() as db:
            out = [(topic(c.device_id, "command"), commands.wire(c)) for c in commands.due(db, utcnow())]
            db.commit()
        for t, payload in out:
            self.client.publish(t, json.dumps(payload, separators=(",", ":")), qos=1, retain=False)

    def _periodic(self, job):
        try:
            with new_session() as db:
                job(db)
                db.commit()
        except SQLAlchemyError:
            log.exception("periodic job failed")

    def _heartbeat(self, db):
        values = dict(at=utcnow(), mqtt_connected=self.client.is_connected(),
                      detail={**self.counts, "inbox": self.inbox.qsize()})
        db.execute(insert(WorkerHeartbeat).values(name="worker", **values)
                   .on_conflict_do_update(index_elements=["name"], set_=values))

    def run(self):
        self.client.connect_async(self.s.mqtt_host, self.s.mqtt_port, keepalive=30)
        self.client.loop_start()
        jobs = {  # seconds between runs
            self._heartbeat: 5,
            lambda db: daily.process_dirty(db, utcnow()): 10,
            lambda db: alerts.evaluate_all(db, utcnow()): 15,
            lambda db: ingest.purge_raw(db, utcnow(), self.s.raw_retention_days): 3600,
        }
        next_run = dict.fromkeys(jobs, 0.0)
        next_outbox = 0.0
        while not self.stop.is_set():
            if items := self._batch(0.25):
                self._ingest(items)
            if time.monotonic() >= next_outbox and self.client.is_connected():
                next_outbox = time.monotonic() + 0.5
                try:
                    self._send_commands()
                except SQLAlchemyError:
                    log.exception("outbox failed")
            for job, every in jobs.items():
                if time.monotonic() >= next_run[job]:
                    self._periodic(job)
                    next_run[job] = time.monotonic() + every
        self.client.disconnect()
        self.client.loop_stop()


def main():
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    worker = Worker(get_settings().require("worker"))
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: worker.stop.set())
    worker.run()


if __name__ == "__main__":
    main()
