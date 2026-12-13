# Acceptance results

Run on 2026-12-12 on Windows 11 with the development broker. "Simulated" means the rule was proven in software with a
simulated board or host-compiled firmware code. No case was run on hardware.

| ID | Result | Evidence |
|---|---|---|
| 01 | Passed | `node testdebug.cjs` in `baseline` prints PASS. Hashes verified |
| 02 | Simulated | `core_test.cpp` `guided()`: C4 absent while C1 to C3 calibrate, repeated samples not counted. `minutes()`: no total |
| 03 | Simulated | `guided()`: 2 kg, factor −13,000 kept negative, second placement refused 40 times, 10 removals per cell. Equal to baseline JavaScript for 6 random runs |
| 04 | Simulated | `calibration()`: original 36-byte record read unchanged over 5 restarts with no write. Reboot under load needs a board |
| 05 | Passed | `test_05_example_is_stored_once_with_net`: 32,000 g gross, 14,000 g net, one row |
| 06 | Passed | `test_06_*`, `test_identity_and_topic_directions` over TLS. Live: second organization gets 404 |
| 07 | Simulated | `test_07_*` and `minutes()`: dropout and saturation give no total and no loss alert |
| 08 | Simulated | `test_08_*`, `test_tare_through_api_and_broker`, `tare()`: one version, recovered after restart |
| 09 | Simulated | `test_09_*`, `tare()`: changed mass, expiry, missing support, restart, unknown clock all refused with a reason |
| 10 | Passed | `test_10_*`: gross and change shown, net unknown, tare refused |
| 11 | Passed | `test_11_*`: observed +1,500 g, adjusted +500 g |
| 12 | Passed | `test_12_*` |
| 13 | Passed | `test_13_*`, `test_receipt_follows_commit_and_survives_worker_restart` |
| 14 | Simulated | `test_14_*`. Each boot has its own random id |
| 15 | Passed in software | `test_15_*`, `test_claim_guessing_is_limited`, `claim()`. Physical button not tested |
| 16 | Passed | Browser at 390 and 1280 px without sideways scrolling, keyboard to a hive with visible focus, arrow keys in the chart, shaded gaps. `docs/screenshots` |
| 17 | Passed | 20 simulated hives through the broker to the dashboard, banner "Simulated data" on every page |
| 18 | **Blocked** | Needs a board, sensors and reference masses. `hivescale validate-scale` is ready to evaluate it. Biological alerts stay prompts until then |
