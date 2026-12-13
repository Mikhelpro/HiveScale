# Status

Last updated 2026-12-12. Environment: Windows 11, Python 3.13, Node 22.18, PostgreSQL 12.4, Flutter 3.32.8.

## Where things stand

| Part | State | Evidence |
|---|---|---|
| Baseline | Unchanged | `verify_bundle.py` and `testdebug.cjs` pass, both run by `dev.py test` |
| Database, API, sign-in, roles | Done | `tests/test_pilot.py`, `tests/test_oidc.py` (mock provider) |
| MQTT worker, receipts, commands | Done against the development broker over TLS | `tests/test_broker.py` |
| 20 simulated hives in 2 organizations | Done | Live run: about 65,000 readings through the broker |
| Dashboard | Done. Checked in a browser at 1280 and 390 px, and by keyboard | `docs/screenshots` |
| Registration, tare, interventions, daily change, alerts | Done, with simulated boards | Tests, and by hand in the browser |
| Scale validation report | Done, synthetic data only | `hivescale validate-scale` |
| Backup and restore | Local drill passes: 25 tables, 134,047 rows | `dev.py drill` |
| Firmware | Compiles for Nano ESP32. **Never run on a board** | 1,508,557 bytes flash (47%), 94,788 bytes RAM (28%) |
| Firmware logic | Host tests pass, calibration equals the baseline JavaScript | `tests/test_firmware.py` |
| Board's local page | Seen in a browser with a pretend board | `firmware/tests/local_page.py` |
| Home trial for one real scale | Done with a pretend scale: sign-in, hive, registration, reading. Not tried with a board or phone | `dev.py trial`, `DEPLOYMENT.md` |
| Phone app | The dashboard can be added to the home screen. Not tried on a phone | `apps/web/public` |
| Flutter app | Flow done with simulated Bluetooth. No real BLE, no camera scan, no OIDC | 6 widget and unit tests |
| Docker Compose | Written. Only `docker compose config` was run | Docker engine is stopped here |
| EMQX configuration | Written, **never loaded by EMQX** | Same rules tested on the development broker |
| Render, free plan | Definition only, never applied. `hivescale-serve` ran here in production mode: migrations, worker restart, password sign-in | `infra/render.yaml` |

Totals: 67 Python tests and 6 Flutter tests pass.

## Next, in order

The owner follows `DEPLOYMENT.md`, part 1. The list below is for the developer.

1. Acceptance 18 and the bench checklist in `FIRMWARE.md`: needs a spare board, four sensors and reference masses.
   This is the next incomplete acceptance test. 02, 03, 04, 07, 08, 09, 14 and 15 also need repeating there.
2. Start Docker and run Compose. It is the first real load of `infra/emqx`.
3. Real Bluetooth transport in the Flutter app (`MOBILE.md`), then a phone test.
4. Owner decisions listed at the end of `DECISIONS.md`, then a staging deployment.

## Known limits and risks

- Alert thresholds are guesses until field data exist. Alerts are inspection prompts only.
- The sign-in and claim rate limits count per API process. Run one API instance, or move them to the database first.
- Free Render database: deleted about six weeks after creation, no backups (DEPLOYMENT.md 2.7).
- Docker image never built here (Docker engine stopped). The first Render deploy is its first build.
- Releasing a scale does not change its MQTT password or setup code. Re-provision it before giving it to another owner.
- One worker handles about 240 messages per second on this laptop. Do not run two: they would share one session.
- Raw messages are kept for 7 days. Readings are kept without limit. No retention policy has been decided.
- A board with no network at all cannot know the time after a power cut. Such readings are kept, labelled and not drawn,
  unless the clock returns during the same boot.
- The work dialog takes the time of the viewer's device, not of the apiary. It says so.
- A newly registered simulated scale shows its first weight within a minute.
- The estimated empty weight for occupied hives is not implemented. Those hives show change only.
