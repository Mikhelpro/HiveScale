# Pilot acceptance checks

These are tests for the new implementation. The included baseline test covers only a subset of the original JavaScript behavior. Record proof, environment and date for each test.

| ID | Exercise | Expected result |
|---|---|---|
| 01 | Run the supplied baseline test from its directory | PASS. Preserve original files |
| 02 | Disconnect C4 while calibrating C1. Repeat an identical sample ID | C1 can progress. Repeated IDs do not count. Whole-hive total unavailable |
| 03 | Use a 2 kg reference and an inverted sensor. Attempt to record two placements without removing the mass | Factor retains negative sign. Second placement refused. Ten removals verified per cell |
| 04 | Upgrade a board with valid wifiCal and reboot under load | All four original factors and offsets survive. No automatic zero |
| 05 | Publish telemetry.example.json twice for the correct seeded device and installation with 18,000 g tare | Exactly one reading, 32,000 g gross and 14,000 g net. Duplicate receipt allowed |
| 06 | Publish as another device, send a mismatched topic ID and request another organization's hive via API | Broker or server rejects each unauthorized action. No leaked diagnostics |
| 07 | Drop a support, saturate it, then restore it | Null total during the error, diagnostics visible, no misleading sudden-loss alert |
| 08 | Confirm a stable empty-hive tare, drop its acknowledgement and retry with the same command ID | One new tare version. Confirmed state recoverable after restart |
| 09 | Change mass during preview, expire the token or disconnect before confirmation | No new tare. Explain reason. No late action on reconnect |
| 10 | Commission an occupied hive without an empty mass | Gross and change available. Empty-hive tare and net remain unknown |
| 11 | Compare 30,500 g yesterday to 32,000 g today after adding 1,000 g feed | Observed +1,500 g. Adjusted +500 g. No honey yield claim |
| 12 | Add 2,000 g empty equipment and increase equipment tare by the same amount | Gross rises 2,000 g. Net and adjusted change remain unchanged in an otherwise constant test |
| 13 | Replay old data after outage, worker restart and device reassignment | Original measurement timestamps, installation and owner retained. No duplicate alerts |
| 14 | Start without synced time and reboot while offline | Uncertain timestamps clearly labeled. Independent boot IDs prevent sequence collisions |
| 15 | Scan the same QR from a second account or use an expired pairing code | Existing ownership protected. No credentials in QR, logs or API traces |
| 16 | Test 390 px mobile and desktop, keyboard navigation and a missing data interval | Controls reachable, chart gap visible, units and measurement age legible |
| 17 | Publish a fresh 20-hive simulated scenario through the broker | Authorized dashboard updates from persisted values. Simulator data remains clearly labeled |
| 18 | Test center and corner reference masses and a fixed load through day/night cycles | Document error, repeatability, drift and tolerances before enabling biological alerts |
