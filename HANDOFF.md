# HiveScale handoff, 2026-12-13

Start here. This package is the complete project as of the date above: beehive scales that weigh around the clock and
report to a cloud dashboard. Using an AI coding agent? Open this folder with it; it reads [AGENTS.md](AGENTS.md) by itself.

## In one minute

| | State |
|---|---|
| Server, database, MQTT worker, web dashboard | Built and tested with simulated scales. 67 automated tests pass |
| Board firmware (Arduino Nano ESP32) | Compiles. **Has never run on a real board** |
| Home trial (one real scale against your computer) | Built and tested with a pretend scale |
| Online deployment (Render and EMQX free plans) | Written and run locally in production mode. **Never deployed** |
| Phone | The dashboard is added to the home screen. A native Flutter app exists but is not needed and not finished |
| Acceptance cases | 10 passed, 7 proven only in simulation, 1 blocked on hardware ([ACCEPTANCE.md](docs/ACCEPTANCE.md)) |

The owner's decisions so far: email and password sign-in (no Google), Render free plan, EMQX Serverless free plan,
Wi-Fi typed into the sketch as before. Open questions are at the end of [DECISIONS.md](docs/DECISIONS.md).

## What is in the package

| Path | What |
|---|---|
| `HANDOFF.md` | This file |
| `AGENTS.md`, `CLAUDE.md` | Instructions for an AI agent: rules, commands, where things are |
| `docs/DEPLOYMENT.md` | **Step-by-step deployment**: home trial, then online |
| `docs/STATUS.md` | What is done, what is next, known limits |
| `docs/DECISIONS.md` | Every design decision and why. Open questions at the end |
| `docs/FIRMWARE.md` | Firmware, wiring, bench checklist for the first real board |
| `docs/OPERATIONS.md` | Secrets, backup, rollback |
| `docs/ACCEPTANCE.md` | Result of each acceptance case |
| `START_HERE.md`, `HiveScale_Cloud_Design.md` | The original brief this was built from. Still binding, see AGENTS.md |
| `baseline/`, `archive/` | The owner's original working firmware. **Read-only.** Checked by `verify_bundle.py` |
| `apps/api`, `services/worker`, `apps/web` | FastAPI server, MQTT worker, React dashboard |
| `firmware/HiveScaleCloud` | New firmware source. `firmware/release/` is generated from it |
| `tools/` | `dev.py` (everything local), development broker, simulated scales |
| `infra/` | Dockerfile, Render Blueprint, Docker Compose and EMQX files |
| `contracts/` | Message schemas and the acceptance cases |
| `SHA256SUMS-HANDOFF.txt` | Checksum of every file in this package |

Not included on purpose: `.env` and `.local/` (this computer's passwords, keys and database), `.venv`, `node_modules`,
build output. They are recreated by the setup below. No real Wi-Fi password, account or farm location is in the package.

## Set up on a new computer

Needs Python 3.12+, Node.js 20+, the programs of PostgreSQL 12 or newer (only the programs; the setup creates its own
database in `.local` on port 55432 and touches no installed server), and optionally g++ and the Arduino IDE.

```powershell
python tools/dev.py setup
```

```powershell
python tools/dev.py reset
```

```powershell
python tools/dev.py up
```

Open http://localhost:8000, sign in as `owner@addis.example` with the password `HIVESCALE_DEMO_PASSWORD` from the new
`.env`. That is synthetic demo data. Stop with Ctrl+C or `python tools/dev.py down`. Check everything:

```powershell
python tools/dev.py test
```

If PostgreSQL's programs are not found, set `PG_BIN` to its `bin` folder. Firmware tests are skipped without g++.
On Linux or macOS the same commands work.

## Deploying

Follow [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). In short:

1. **Save the board's calibration** from `http://BOARD/data` while the old sketch runs.
2. **Upload** `firmware/release/HiveScaleCloud/HiveScaleCloud.ino` (Wi-Fi lines filled in, partition "With FAT", never
   erase flash). Send `HIVESCALE calibration` over USB and compare with step 1.
3. **Home trial:** `dev.py trial`, `dev.py scale HS-0001`, `dev.py up --trial`. The computer must be on a router or
   hotspot, not directly on the internet; the tool refuses a public address. Send the identity line over USB, register
   the scale in the dashboard, run the bench checklist in `FIRMWARE.md`.
4. **Online:** private GitHub repository, EMQX Serverless with spend limit 0 and the topic rules from the guide, Render
   Blueprint `infra/render.yaml`. Then `dev.py online create-org …`, `dev.py online set-password …` and
   `dev.py online provision-device …` from your own computer.

Free plan warning: the Render database is deleted about six weeks after it is created, without backups. Upgrade it
before day 30 if the data matters.

## Where to pick up

In order, from [STATUS.md](docs/STATUS.md):

1. First real board: the bench checklist in `FIRMWARE.md`, then acceptance 18 with reference masses. Everything about
   the firmware is unproven until then. Use a spare board and save the calibration first.
2. First online deployment as in the guide. The Docker image has never been built (no Docker engine was available).
3. Owner decisions in `DECISIONS.md`, especially a lasting database before real data.
4. Later: real Bluetooth, QR scanning and sign-in in the Flutter app (`docs/MOBILE.md`), if a native app is wanted.

Keep `docs/STATUS.md` and `docs/DECISIONS.md` current as you go, so the next person can continue the same way.
