# HiveScale

Beehive scales that measure around the clock, with a cloud dashboard. `baseline/` and `archive/` are the original
working firmware and are never edited. Everything else was built next to them.

| Folder | What it is |
|---|---|
| `apps/api` | FastAPI server, database models, migrations, operator commands |
| `apps/web` | React dashboard, served by the API |
| `apps/mobile` | Flutter setup app. Bluetooth is simulated so far |
| `services/worker` | MQTT to PostgreSQL, commands, daily summaries, alerts |
| `firmware/HiveScaleCloud` | New board firmware. Upload file: `firmware/release/HiveScaleCloud/HiveScaleCloud.ino` |
| `tools` | Local development command, development broker, simulated boards |
| `contracts` | Message schemas and acceptance cases |
| `infra` | Docker, EMQX and Render definitions. None is deployed |
| `docs` | [**Handoff**](HANDOFF.md), [**deployment guide**](docs/DEPLOYMENT.md), [status](docs/STATUS.md), [decisions](docs/DECISIONS.md), [acceptance results](docs/ACCEPTANCE.md), [operations](docs/OPERATIONS.md), [firmware and bench checklist](docs/FIRMWARE.md), [mobile app](docs/MOBILE.md) |

## Run it locally

Needs Python 3.12+, Node.js 20+ and the PostgreSQL 12+ programs. An installed PostgreSQL server is not touched: a
separate one is created in `.local` on port 55432. Set `PG_BIN` if its programs are not found.

```powershell
python tools/dev.py setup
python tools/dev.py reset
python tools/dev.py up
```

Open http://localhost:8000 and sign in as `owner@addis.example`. The password is `HIVESCALE_DEMO_PASSWORD` in `.env`.
Other accounts with the same password: `tech@`, `keeper@` and `viewer@addis.example`, and `owner@bahirdar.example` in
a second organization. After `reset`, 14 days of history take a few minutes to arrive through the broker.
Health: http://localhost:8000/readyz. API reference: http://localhost:8000/api/docs.

Register the spare scale: open Scales, choose Register, use `HS-0021` with the setup code printed by `reset`, and
press its button with `.venv/Scripts/hivescale-sim press HS-0021`.

```powershell
python tools/dev.py down
python tools/dev.py test
python tools/dev.py drill
```

`test` runs the bundle check, the baseline test, and all server, broker and firmware logic tests. `drill` restores a
backup into a scratch database and compares it. In `apps/mobile` run `flutter test`. Compile the firmware with
`python firmware/build.py --compile`.

With Docker instead: `python tools/dev.py env`, then
`docker compose --env-file .env -f infra/docker-compose.yml up --build`. This path has not been run yet.
