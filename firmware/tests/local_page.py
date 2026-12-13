"""Shows the board's local page in a browser with a pretend board. Only for looking at the page.

  python firmware/tests/local_page.py      then open http://localhost:8010 (setup code TEST-TEST-TEST-TEST)
"""
import json
import math
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hivescale.security import pairing_key, same
import hashlib
import hmac

SRC = Path(__file__).resolve().parents[1] / "HiveScaleCloud"
KEY = pairing_key("TEST-TEST-TEST-TEST")
MODES = ["empty", "place", "remove"]
board = {"mode": "idle", "cell": 0, "trials": 0, "mass": 0, "rev": 7, "nonce": secrets.token_hex(16), "since": time.time(), "start": time.time()}
PAIRS = [[10000, 12000], [10000, -13000], [10000, 14500], [10000, 11200]]
broken = "--broken" in sys.argv


def data():
    t = time.time()
    load = [8.2, 7.9, 8.1, 7.8] if board["mode"] == "idle" else [board["mass"] if i == board["cell"] and board["mode"] == "place" else 0 for i in range(4)]
    raw = [round(z + f * kg + 20 * math.sin(t * 3 + i)) for i, (kg, (z, f)) in enumerate(zip(load, PAIRS))]
    n, fault = min(10, int((t - board["since"]) * 10)), ["", "", "", "No data" if broken else ""]
    g = [None if fault[i] or not board["rev"] else round(1000 * (raw[i] - z) / f) for i, (z, f) in enumerate(PAIRS)]
    busy = board["mode"] in MODES
    return {"id": "HS-0007", "fw": "page demo", "rev": board["rev"], "readable": True, "g": g, "gross": None if None in g else sum(g), "raw": raw,
            "count": [0 if f else int((t - board["start"]) * 10) for f in fault], "age": [40] * 4, "faults": fault,
            "cal": {"mode": board["mode"], "cell": board["cell"], "trials": board["trials"], "mass": board["mass"], "n": n if busy else 0,
                    "mean": raw[board["cell"] % 4], "reason": f"Collecting readings · {n}/10" if busy and n < 10 else "", "draft": PAIRS},
            "tare": {"version": 1, "mass_g": 18000}, "clock": True, "mqtt": True, "queue": 0, "window": 540, "nonce": board["nonce"]}


def act(action):
    word, _, arg = action.partition(" ")
    m = board["mode"]
    if word == "start":
        board.update(mode="empty", cell=0, trials=0, mass=float(arg))
    elif word == "capture":
        if m == "place":
            board.update(mode="remove", trials=board["trials"] + 1)
        elif board["trials"] == 10:
            board.update(mode="review" if board["cell"] == 3 else "empty", cell=board["cell"] + 1, trials=0)
        else:
            board["mode"] = "place"
    elif word == "restart":
        board.update(mode="empty", trials=0)
    elif word in ("cancel", "save", "zero"):
        board.update(mode="idle", rev=board["rev"] + (word != "cancel"))
    board.update(since=time.time(), nonce=secrets.token_hex(16))


class Page(BaseHTTPRequestHandler):
    def reply(self, code, body, kind="text/plain"):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        if self.path == "/data":
            return self.reply(200, json.dumps(data()), "application/json")
        self.reply(200, (SRC / "page.html").read_text("utf-8").replace("/*page.js*/", (SRC / "page.js").read_text("utf-8")), "text/html")

    def do_POST(self):
        action = self.rfile.read(int(self.headers["Content-Length"])).decode()
        proof = hmac.new(KEY.encode(), f"{board['nonce']}\n{action}".encode(), hashlib.sha256).hexdigest()
        if not same(proof, self.headers.get("X-Hive-Proof", "")):
            return self.reply(403, "The setup code does not match this scale.")
        act(action)
        self.reply(200, "ok")

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8010), Page).serve_forever()
