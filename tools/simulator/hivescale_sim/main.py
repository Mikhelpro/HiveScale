"""Runs the seeded synthetic boards against the real broker, each with its own credential and TLS.

  hivescale-sim                 connect all boards, replay missed history, then measure every minute
  hivescale-sim press HS-0021   press the setup button of one board (opens pairing for ten minutes)
"""
import argparse
import json
import logging
import os
import signal
import ssl
import threading
import time
from datetime import timedelta

import paho.mqtt.client as mqtt

from hivescale.config import ROOT, get_settings
from hivescale.contracts import topic
from hivescale.db import utcnow

from .board import Board

LOCAL = ROOT / ".local"
SCENARIO, STATE, PRESS = LOCAL / "simulator.json", LOCAL / "simulator-state.json", LOCAL / "simulator-press"
log = logging.getLogger("hivescale.simulator")


class Link:
    """One board's MQTT connection."""

    def __init__(self, spec, state, tz):
        s = get_settings()
        self.lock = threading.RLock()
        self.board = Board(spec, self.send, utcnow(), state, tz)
        self.backlog = self.board.history(self.board.started)
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.board.id, clean_session=True)
        c.username_pw_set(self.board.id, spec["mqtt_password"])
        if s.mqtt_tls:
            c.tls_set(ca_certs=s.mqtt_ca_file or None, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
        c.will_set(topic(self.board.id, "status"), json.dumps(self.board.last_will()), qos=1, retain=True)
        c.on_connect, c.on_message = self._connected, self._message
        c.reconnect_delay_set(1, 30)
        self.client, self.host, self.port = c, s.mqtt_host, s.mqtt_port

    def send(self, suffix, payload):
        self.client.publish(topic(self.board.id, suffix), json.dumps(payload, separators=(",", ":")), qos=1, retain=suffix == "status")

    def _connected(self, client, _u, _f, reason, _p):
        if reason.is_failure:
            return log.error("%s refused: %s", self.board.id, reason)
        client.subscribe([(topic(self.board.id, "command"), 1), (topic(self.board.id, "receipt"), 1)])
        with self.lock:
            self.board.in_flight.clear()
            self.send("status", self.board.status(utcnow()))

    def _message(self, _c, _u, msg):
        data = json.loads(msg.payload)
        with self.lock:
            if msg.topic.endswith("/receipt"):
                self.board.on_receipt(data)
                self.board.pump(utcnow(), self.backlog)
            elif not msg.retain:  # a retained command is never valid
                self.board.on_command(data, utcnow())


def press(device_id: str):
    PRESS.mkdir(parents=True, exist_ok=True)
    (PRESS / device_id).touch()
    print(f"Pressed the setup button of {device_id}. Pairing stays open for ten minutes.")


def run(tare_seconds: float):
    scenario = json.loads(SCENARIO.read_text("utf-8"))
    states = json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    links, unplugged = [], {}
    for spec in scenario["boards"]:
        spec["tare_seconds"] = tare_seconds
        links.append(Link(spec, states.get(spec["device_id"]), scenario["timezone"]))
    live = [link for link in links if link.board.profile != "offline"]
    silent = [link for link in links if link.board.profile == "offline"]
    for link in list(silent):
        if states.get(link.board.id, {}).get("backlog_done"):  # it lost power in an earlier run and stays off
            silent.remove(link)
            links.remove(link)
            unplugged[link.board.id] = states[link.board.id]
    for link in links:
        link.client.connect_async(link.host, link.port, keepalive=30)
        link.client.loop_start()
    log.info("%d synthetic boards started", len(links))
    next_status = next_measure = next_save = 0.0
    while not stop.wait(0.2):
        now, tick = utcnow(), time.monotonic()
        if PRESS.exists():
            for f in PRESS.iterdir():
                for link in live:
                    if link.board.id == f.name:
                        link.board.pairing_until = now + timedelta(minutes=10)
                        next_status = 0
                f.unlink()
        measure, status = tick >= next_measure, tick >= next_status
        for link in live:
            with link.lock:
                if measure:
                    link.board.measure(now)
                if status and link.client.is_connected():
                    link.send("status", link.board.status(now))
                link.board.tick(now)
                if link.client.is_connected():
                    link.board.pump(now, link.backlog)
        for link in list(silent):  # replays its history, then loses power without a goodbye
            with link.lock:
                if link.client.is_connected():
                    link.board.pump(now, link.backlog)
                if link.board.backlog_done and not link.board.queue:
                    link.client.will_clear()
                    link.send("status", link.board.last_will())
                    time.sleep(0.2)
                    link.client.disconnect()
                    silent.remove(link)
        if measure:
            next_measure = tick + 60
        if status:
            next_status = tick + 30
        if tick >= next_save:
            next_save = tick + 5
            states = unplugged | {link.board.id: link.board.state() for link in links}
            tmp = STATE.with_suffix(".tmp")
            tmp.write_text(json.dumps(states), "utf-8")
            os.replace(tmp, STATE)
    for link in links:
        link.client.disconnect()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", nargs="?", choices=["press"])
    p.add_argument("device", nargs="?")
    p.add_argument("--tare-seconds", type=float, default=10, help="real seconds the simulated 60 second tare window takes")
    a = p.parse_args()
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s %(message)s")
    press(a.device) if a.action == "press" else run(a.tare_seconds)


if __name__ == "__main__":
    main()
