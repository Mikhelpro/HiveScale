"""Firmware logic compiled for this computer. This is not hardware validation."""
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from hivescale.contracts import schema_error
from hivescale.security import claim_proof, pairing_key

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "firmware" / "tests"
GXX = shutil.which("g++")
pytestmark = pytest.mark.skipif(not GXX, reason="g++ is not installed")


@pytest.fixture(scope="module")
def core(tmp_path_factory):
    exe = tmp_path_factory.mktemp("fw") / "core_test.exe"
    # The calibration struct and its validity rule, cut from the untouched old sketch.
    old = (ROOT / "baseline" / "HiveScale_Debug" / "HiveScale_Debug.ino").read_text("utf-8")
    struct = old[old.index("struct Calibration {"):old.index("Calibration cal = {};")]
    rule = old[old.index("bool validCalibration("):old.index("void readCells()")]
    part = exe.with_name("old_sketch.inc")
    part.write_text(struct + rule, "utf-8")
    subprocess.run([GXX, f'-DOLD_SKETCH="{part.as_posix()}"', "-std=c++11", "-O1", "-Wall", "-Wextra", "-Wno-missing-field-initializers", "-static",
                    str(TESTS / "core_test.cpp"), "-o", str(exe)], check=True)
    return lambda *args, text=None: subprocess.run([str(exe), *args], input=text, capture_output=True, text=True, encoding="utf-8", timeout=60)


def test_instrument_logic(core):
    """Acceptance 02, 03, 04, 07, 08 and 09 at the level of the firmware's own code."""
    out = core()
    assert out.returncode == 0, out.stdout


def test_messages_match_the_contracts(core):
    lines = [json.loads(x) for x in core("json").stdout.splitlines()]
    assert len(lines) == 6
    for message in lines:
        assert not schema_error("ack" if "outcome" in message else "telemetry", message), message
    example = json.loads((ROOT / "contracts" / "telemetry.example.json").read_text())
    assert {k: lines[0][k] for k in ("gross_g", "cell_g", "observed_at", "seq")} == {k: example[k] for k in ("gross_g", "cell_g", "observed_at", "seq")}
    assert lines[1]["gross_g"] is None and lines[1]["cell_g"][3] is None and lines[1]["clock_synced"] is False
    assert lines[1]["faults"] == ["C4_NO_DATA", "CALIBRATING"] and lines[1]["installation_id"] is None
    # The server accepts the proof computed by the firmware.
    assert lines[4]["result"]["proof"] == claim_proof(pairing_key("ABCD-EFGH-JKMN-PQRS"), "HS-0007", "00112233445566778899aabbccddeeff")


@pytest.mark.parametrize("seed", range(6))
def test_calibration_matches_the_baseline_javascript(core, seed):
    """The same samples, including bad placements, give the same decisions and factors as the browser code."""
    rng = random.Random(seed)
    steps = []
    for factor in (12000, -13000, 14500, 11200):
        zero = rng.randint(-90000, 90000)

        def hold(kg, noise=40, n=10):
            steps.extend(f"s {round(zero + factor * kg + rng.randint(-noise, noise))}" for _ in range(n))
            steps.append("c")

        hold(0, n=7), hold(0)
        for _ in range(10):
            if rng.random() < .3:
                hold(rng.choice([0, 0.001, 2.6]) if steps else 0, noise=rng.choice([10, 900]))
            # After a wrong first placement both programs may be one step ahead, so always settle both ways.
            hold(2), hold(2), hold(0), hold(0.4), hold(0)
    text = "\n".join(steps) + "\n"
    ours = core("replay", text=text).stdout.splitlines()
    base = subprocess.run([shutil.which("node"), str(TESTS / "replay_baseline.cjs")], input=text, capture_output=True, text=True, encoding="utf-8")
    assert base.returncode == 0, base.stderr
    assert len(ours) > 100 and ours == base.stdout.splitlines()


def test_local_page_signs_like_the_board():
    """The page's own SHA-256 and HMAC, needed because plain http has no crypto.subtle."""
    import hashlib
    import hmac
    key, message = pairing_key("ABCD-EFGH-JKMN-PQRS"), "00ff\nstart 2 é" + "x" * 80
    js = (TESTS.parent / "HiveScaleCloud" / "page.js").read_text("utf-8")
    functions = js[js.index("function sha("):js.index("function msg(")]
    script = functions + "const [c,m]=process.argv.slice(1);console.log(hmac(hex(sha(text('hivescale-pair-v1|'+c))),m))"
    out = subprocess.run([shutil.which("node"), "-e", script, "ABCDEFGHJKMNPQRS", message], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest()


def test_release_sketch_is_current():
    import sys
    sys.path.insert(0, str(ROOT / "firmware"))
    import build
    page = build.page_header()
    assert (build.SRC / "page.h").read_text("utf-8") == page
    assert (build.OUT / "HiveScaleCloud.ino").read_text("utf-8") == build.single_file(page)


def test_usb_identity_line():
    from hivescale.cli import serial_line
    line = serial_line("HS-0022", "p" * 43, "ABCD-EFGH-JKMN-PQRS", "broker.example:8883", "-----BEGIN CERTIFICATE-----\nAA\n-----END CERTIFICATE-----\n")
    assert line.startswith('HIVESCALE {"device_id"') and line.count("\n") == 1 and len(line) < 4095
    with pytest.raises(SystemExit):
        serial_line("HS-0022", "p", "c", "b:1", "not a certificate")
