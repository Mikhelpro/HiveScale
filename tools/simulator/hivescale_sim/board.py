"""A synthetic HiveScale board: the behaviour the firmware must match, without hardware or network.

The class only exchanges dictionaries through `send(suffix, payload)`, so tests can drive it directly."""
import hashlib
import math
import secrets
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from hivescale.security import claim_proof, pairing_key

FIRMWARE = "sim-1"
SPLIT = (0.26, 0.25, 0.25)
PREVIEW_TTL_S = 180
COMPARABLE_G = 100  # a confirm is refused when the mass moved more than this since the preview
MAX_IN_FLIGHT = 50


def iso(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class Board:
    def __init__(self, spec: dict, send, now: datetime, state: dict | None = None, tz="Africa/Addis_Ababa"):
        self.spec, self.send, self.zone = spec, send, ZoneInfo(tz)
        self.id, self.profile = spec["device_id"], spec["profile"]
        self.started = now
        self.boot_id = str(uuid.uuid4())
        self.seq = 0
        # Everything below survives a restart, like NVS on the board.
        state = state or {}
        self.installation_id = state.get("installation_id", spec["installation_id"])
        self.tare = state.get("tare", dict(spec["tare"]))
        self.calibration = spec["calibration"]
        self.results = OrderedDict(state.get("results", {}))  # command_id -> acknowledgement
        self.confirmed_until = state.get("confirmed_until")
        self.step_at = state.get("step_at", iso(now - timedelta(minutes=25)))
        self.pairing_until: datetime | None = None
        self.preview: dict | None = None
        self.pending: tuple | None = None  # (due time, command, samples)
        self.queue: OrderedDict = OrderedDict()  # (boot, seq) -> record awaiting a durable receipt
        self.in_flight: dict = {}
        self.missing_cells = {3} if self.profile == "broken_cell" else set()
        self.backlog_done = False
        self.extra_g = 0  # test hook: mass placed on the platform by hand

    def state(self) -> dict:
        return {"installation_id": self.installation_id, "tare": self.tare, "results": dict(list(self.results.items())[-20:]),
                "confirmed_until": self.confirmed_until, "step_at": self.step_at, "backlog_done": self.backlog_done}

    # --- physics ---------------------------------------------------------------------------------------

    def gross(self, at: datetime) -> int:
        s = self.spec
        g = s["empty_g"] + s["contents_g"] + self.extra_g
        g += s["slope_g_day"] * (at - parse(s["start"])).total_seconds() / 86400
        g += sum(m for when, m in s["masses"] if parse(when) <= at)
        if self.profile != "empty":
            hour = at.astimezone(self.zone)
            hour = hour.hour + hour.minute / 60
            if 7 < hour < 18:  # foragers away during the day
                g -= 320 * math.sin(math.pi * (hour - 7) / 11) ** 2
        if self.profile == "sudden_loss" and at >= parse(self.step_at):
            g -= 2600
        return round(g) + self._noise(at, 15)

    def _noise(self, at: datetime, size: int) -> int:
        digest = hashlib.sha256(f"{self.id}{int(at.timestamp()) // 60}".encode()).digest()
        return digest[0] % (2 * size + 1) - size

    def cells(self, at: datetime) -> list:
        gross = self.gross(at)
        out = [round(gross * part) for part in SPLIT]
        out.append(gross - sum(out))
        broken = self.missing_cells if self.profile != "broken_cell" or at > self.started - timedelta(hours=3) else set()
        return [None if i in broken else g for i, g in enumerate(out)]

    # --- records ---------------------------------------------------------------------------------------

    def record(self, at: datetime, boot_id: str, seq: int) -> dict:
        cells = self.cells(at)
        whole = None not in cells
        # Grams to counts and back, as a real HX711 channel would report.
        raw = [None if g is None else round(z + g * f / 1000) for g, (z, f) in zip(cells, self.calibration["pairs"])]
        return {"schema": 1, "device_id": self.id, "installation_id": self.installation_id, "boot_id": boot_id, "seq": seq,
                "observed_at": iso(at), "uptime_s": max(0, int((at - min(self.started, parse(self.spec["start"]))).total_seconds())),
                "clock_synced": True, "window_s": 60, "valid_seconds": 59 if whole else 0, "cell_g": cells,
                "gross_g": sum(cells) if whole else None, "range_g": 18 + abs(self._noise(at, 12)) if whole else None, "raw": raw,
                "calibration_version": self.calibration["version"], "tare_version": self.tare["version"],
                "faults": [f"C{i + 1}_NO_DATA" for i, g in enumerate(cells) if g is None], "rssi_dbm": -58 - self._noise(at, 6) % 20,
                "firmware": FIRMWARE, "synthetic": True}

    def history(self, until: datetime):
        """Records measured before this run. Dense around the baseline window and for the last day."""
        at = parse(self.confirmed_until) if self.confirmed_until else parse(self.spec["start"])
        at = at.replace(second=0, microsecond=0) + timedelta(minutes=1)
        if not self.installation_id:
            return
        if self.profile == "offline":
            until -= timedelta(hours=6)
        boot = str(uuid.uuid5(uuid.NAMESPACE_OID, self.id + iso(at)))
        while at < until:
            local = at.astimezone(self.zone)
            dense = at > until - timedelta(hours=25) or (3, 55) <= (local.hour, local.minute) <= (4, 35)
            if dense or local.minute % 15 == 0:
                yield self.record(at, boot, int(at.timestamp()) // 60)
            at += timedelta(minutes=1)

    def measure(self, now: datetime):
        self.seq += 1
        self._push(self.record(now, self.boot_id, self.seq), front=True)

    def _push(self, rec: dict, front=False):
        key = (rec["boot_id"], rec["seq"])
        self.queue[key] = rec
        if front:
            self.queue.move_to_end(key, last=False)

    def pump(self, now: datetime, backlog=None):
        """Send queued records in bounded batches. Unconfirmed ones are sent again after 30 seconds."""
        while backlog is not None and len(self.queue) < MAX_IN_FLIGHT * 2:
            rec = next(backlog, None)
            if rec is None:
                self.backlog_done = True
                break
            self._push(rec)
        self.in_flight = {k: t for k, t in self.in_flight.items() if k in self.queue and (now - t).total_seconds() < 30}
        for key, rec in list(self.queue.items()):
            if len(self.in_flight) >= MAX_IN_FLIGHT:
                break
            if key not in self.in_flight:
                self.in_flight[key] = now
                self.send("telemetry", rec)

    def on_receipt(self, receipt: dict):
        rec = self.queue.pop((receipt["boot_id"], receipt["seq"]), None)
        self.in_flight.pop((receipt["boot_id"], receipt["seq"]), None)
        # While history is still replaying, a newer live record must not hide the part not yet sent.
        settled = self.backlog_done or (rec and rec["boot_id"] != self.boot_id)
        if rec and settled and rec["observed_at"] > (self.confirmed_until or ""):
            self.confirmed_until = rec["observed_at"]

    def status(self, now: datetime) -> dict:
        rec = self.record(now, self.boot_id, 0)
        return {"schema": 1, "device_id": self.id, "boot_id": self.boot_id, "online": True, "sent_at": iso(now),
                "uptime_s": int((now - self.started).total_seconds()), "firmware": FIRMWARE, "reset_reason": "simulator start",
                "rssi_dbm": rec["rssi_dbm"], "installation_id": self.installation_id, "queue_depth": len(self.queue), "queue_dropped": 0,
                "pairing_open": bool(self.pairing_until and now < self.pairing_until), "calibration": self.calibration, "tare": self.tare,
                "cells": [{"raw": raw, "age_ms": None if raw is None else 40, "spread": None if raw is None else 55,
                           "count": None if raw is None else int((now - self.started).total_seconds() * 10),
                           "fault": "No data" if raw is None else None} for raw in rec["raw"]]}

    def last_will(self) -> dict:
        return {"schema": 1, "device_id": self.id, "boot_id": self.boot_id, "online": False}

    # --- commands --------------------------------------------------------------------------------------

    def on_command(self, cmd: dict, now: datetime):
        if cmd["device_id"] != self.id:
            return
        if cmd["command_id"] in self.results:  # already handled: answer again, do not act again
            return self.send("ack", {**self.results[cmd["command_id"]], "replayed": True})
        if self.pending and self.pending[1]["command_id"] == cmd["command_id"]:
            return None
        if now >= parse(cmd["expires_at"]):
            return self._finish(cmd, "expired", now, "expired")
        if cmd["type"] not in ("set_installation", "claim_challenge") and cmd["installation_id"] != self.installation_id:
            return self._finish(cmd, "rejected", now, "installation_mismatch")
        getattr(self, "_" + cmd["type"])(cmd, now)

    def _finish(self, cmd, outcome, now, reason=None, result=None):
        ack = {"schema": 1, "device_id": self.id, "command_id": cmd["command_id"], "type": cmd["type"], "boot_id": self.boot_id,
               "outcome": outcome, "reason": reason, "replayed": False, "at": iso(now), "calibration_version": self.calibration["version"],
               "tare_version": self.tare["version"], "result": result}
        self.results[cmd["command_id"]] = ack
        self.send("ack", ack)

    def _set_installation(self, cmd, now):
        new = cmd["params"]["installation_id"]
        if new != self.installation_id:
            # A tare belongs to one hive. The version keeps counting so it is never reused.
            self.installation_id, self.preview = new, None
            self.confirmed_until = iso(now)
        self._finish(cmd, "applied", now)

    def _claim_challenge(self, cmd, now):
        if not self.pairing_until or now >= self.pairing_until:
            return self._finish(cmd, "rejected", now, "pairing_closed")
        self.pairing_until = None
        proof = claim_proof(pairing_key(self.spec["setup_code"]), self.id, cmd["params"]["nonce"])
        self._finish(cmd, "applied", now, None, {"proof": proof})

    def _tare_preview(self, cmd, now):
        if None in self.cells(now):
            return self._finish(cmd, "rejected", now, "support_missing")
        if cmd["params"]["calibration_version"] != self.calibration["version"]:
            return self._finish(cmd, "rejected", now, "calibration_changed")
        self.pending = (now + timedelta(seconds=self.spec.get("tare_seconds", 60)), cmd, self.extra_g)

    def tick(self, now: datetime):
        if not self.pending or now < self.pending[0]:
            return
        (_, cmd, extra), self.pending = self.pending, None
        if None in self.cells(now):
            return self._finish(cmd, "rejected", now, "support_missing")
        if extra != self.extra_g:
            return self._finish(cmd, "rejected", now, "unstable")
        expires = now + timedelta(seconds=PREVIEW_TTL_S)
        self.preview = {"token": secrets.token_hex(16), "mass_g": self.gross(now), "expires": expires,
                        "calibration": self.calibration["version"], "tare": self.tare["version"]}
        self._finish(cmd, "applied", now, None, {
            "preview_token": self.preview["token"], "mass_g": self.preview["mass_g"], "range_g": 22, "valid_seconds": 60,
            "measured_at": iso(now), "expires_at": iso(expires), "calibration_version": self.preview["calibration"],
            "tare_version": self.preview["tare"]})

    def _tare_confirm(self, cmd, now):
        p, params = self.preview, cmd["params"]
        reason = ("preview_unknown" if not p or p["token"] != params["preview_token"] else
                  "preview_expired" if now >= p["expires"] else
                  "support_missing" if None in self.cells(now) else
                  "calibration_changed" if not params["calibration_version"] == p["calibration"] == self.calibration["version"] else
                  "tare_changed" if not params["expected_tare_version"] == p["tare"] == self.tare["version"] else
                  "mass_changed" if abs(self.gross(now) - p["mass_g"]) > COMPARABLE_G else None)
        if reason:
            return self._finish(cmd, "rejected", now, reason)
        self.preview = None  # a token works once
        self.tare = {"version": self.tare["version"] + 1, "mass_g": p["mass_g"], "command_id": cmd["command_id"],
                     "installation_id": self.installation_id, "applied_at": iso(now)}
        self._finish(cmd, "applied", now, None, {"tare_version": self.tare["version"], "mass_g": p["mass_g"], "applied_at": iso(now)})
