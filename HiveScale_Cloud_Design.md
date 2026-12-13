# HiveScale Cloud | Pilot design v0.1

Decision proposal for a four-HX711 Arduino Nano ESP32 scale, Flutter commissioning app, EMQX broker and Render backend. All examples are synthetic. No infrastructure has been provisioned.

## 1. What the beekeeper sees

**Apiary overview** — Show hives with active alerts first. Each row shows last valid weight, time of last contact, adjusted change since yesterday, seven-day trend, and sensor health. Separate disconnected devices from connected devices with bad measurements. Include a list view for farms where GPS is unavailable.

**Hive detail** — Place three numbers above the graph. Show gross mass, mass above empty-hive tare, and daily change adjusted for recorded interventions. Provide 24-hour, 7-day and 30-day views. Plot gaps honestly. Mark every tare, box change, feed, inspection, harvest and observed swarm. Selecting a point reveals exact time, four support readings, quality and any annotations. Add a toggle for gross weight so that a new tare can never hide a physical change.

**Action log** — One tap to start an inspection and one to finish. Record signed added or removed mass in grams, or leave it unknown. For harvesting, distinguish gross removed equipment plus contents from the mass of extracted honey actually weighed. Preserve who recorded the action, its time, optional notes and subsequent corrections.

**Diagnostics** — Keep the existing local debug page for commissioning. In the cloud, show cell grams, last raw counts, age, spread, calibration version, firmware, Wi-Fi strength, last reboot and queued records. Only show battery charge if measured. Limit local configuration writes to physically enabled authenticated sessions.

## 2. A scale, a hive and a colony have different lifetimes

- A device ID follows the electronics. The QR label belongs to this device.
- A hive ID follows the physical hive. Its empty equipment list and location can change.
- A colony ID follows an occupancy period. If a hive is repopulated, begin a new period. Preserve the previous colony's records.
- A time-bounded installation links one scale to one hive. Resolve delayed readings using the installation at measurement time. Never attach old offline readings to the device's new owner.

## 3. Commissioning and tare

1. An authenticated owner or technician selects an apiary. Ask for GPS permission or allow a manual map pin. Store coordinates with the apiary in the cloud. Do not publish coordinates repeatedly.
2. Scan a public QR device identifier. Require a separate protected setup code or proof of possession and a short, physically enabled pairing window. The QR alone cannot transfer ownership. Reject competing claims in a database transaction.
3. Use encrypted BLE provisioning with a unique per-device secret. Send the local Wi-Fi credentials directly from Flutter to the ESP32. Do not log them. A web dashboard can handle claims and connected-device actions. Keep Flutter as the primary BLE client.
4. The ESP32 connects to EMQX over TLS with its own identity. Verify the server certificate. Match the device's one-time online challenge with the app session before completing the claim. Use separate credentials for the ingestion service.
5. Read the existing calibration. Preserve the current wifiCal record and its four offsets and slopes. Recalibrate only if necessary. Verify the assembled empty platform and a known test load at the center and near each support.
6. Zero the bare platform once. Place the full empty hive, including the actual lid, bottom board, frames and supers. Ensure no part rests on an external support. Wait for a stable 60-second window. Display its measured mass and equipment list before confirmation. Store a separate immutable tare record and persist the active version on the board.
7. For occupied hives with unknown empty weight, start in change-only mode. A starting reference records gain or loss since installation. Leave empty-hive tare unknown until measured or explicitly entered as an estimate. Never auto-zero on boot.
8. Revalidate after moving the scale or recalibrating. Store a fresh tare version if needed. Show old data against the baseline effective at that time. Treat an equipment change as a signed adjustment to empty mass only when its dry equipment mass is known.

### Remote write protocol

Use a preview then confirm flow for tare. Preview returns measured mass, quality, timestamp and a short-lived token. Confirm includes token, installation ID, calibration version, expected tare version and command ID. Reject expired, unstable, changed or offline requests. Require comparable mass at confirmation. Save atomically before returning the board's acknowledgement with the applied value and version. Duplicate command IDs return the prior result. Mark missing acknowledgements as unconfirmed and reconcile from reported state. Never retain action commands in MQTT.

## 4. Measurement and transport

Assume continuous power and Wi-Fi for the first pilot. Measure all supports locally, form a stable, time-aligned estimate every second and save one representative record per minute with range and valid sample count. Use a short pre/post-event buffer for abrupt changes. Do not filter sustained steps away. Compare a battery budget before choosing this policy for solar sites.

For cell i, grams = round(1000 × (raw counts − unloaded offset) / signed counts per kg). Gross is the sum of all four calibrated support forces expressed in grams after platform zero. Allow negative small offsets. If a channel is missing, stale or saturated, send available diagnostics and null gross. Do not sum three cells. Net is gross minus effective empty equipment tare when both are valid. Preserve negative net for investigation.

Suggested topics under hivescale/v1/devices/{device_id}/

| Suffix | Direction | Purpose |
|---|---|---|
| telemetry | Board to cloud | One-minute records, QoS 1, never retained |
| status | Board to cloud | Retained online state, boot ID and last will for offline, plus heartbeat |
| command | Cloud to board | Authorized short-lived request, QoS 1, never retained |
| ack | Board to cloud | Command outcome and applied versions |
| receipt | Cloud to board | Application acknowledgement after durable storage |

Restrict each device to its own topic directions in EMQX. Derive authorization from authenticated identity and topic. Reject a conflicting payload ID. The browser and Flutter use the backend API. Neither receives administrative broker credentials.

Example telemetry for device HS-0007. Time is UTC. Cell order is left rear, left front, right rear, right front.

```json
{
  "schema": 1,
  "device_id": "HS-0007",
  "installation_id": "install-03",
  "boot_id": "65c91f2f-3895-4994-bca6-7056ba55221c",
  "seq": 145,
  "observed_at": "2026-12-12T03:00:00Z",
  "uptime_s": 8720,
  "clock_synced": true,
  "window_s": 60,
  "valid_seconds": 59,
  "cell_g": [8200, 7900, 8100, 7800],
  "gross_g": 32000,
  "range_g": 24,
  "calibration_version": 3,
  "tare_version": 1,
  "faults": [],
  "rssi_dbm": -69,
  "firmware": "pilot-1"
}
```

- Use a new random boot ID per restart. Deduplicate on device, boot ID and sequence. Store received_at separately. Validate the sum and value ranges. Preserve raw payloads for troubleshooting under a limited retention policy.
- Buffer compact records in a bounded, wear-aware flash queue. Size it against the actual free partition. At 96 bytes per record, 72 hours requires 414,720 bytes before metadata. Report overruns. Retry with backoff. MQTT broker receipt alone does not prove a database write.
- On reconnect, prefer current status, then replay backlog in bounded batches. Confirm durable inserts, including duplicates, via receipt. Suppress old emergency notifications on replay and recompute historical summaries. If booted offline without time, preserve uptime and sequence. Recover timestamps from a same-boot time anchor or mark time uncertain.
- At one record per minute, 100 hives generate 144,000 records per day and 4.32 million per 30 days, excluding status and events. Plan retention and database indexes accordingly.

## 5. Backend and permissions

Render web service runs FastAPI and serves the responsive web app. A Render background worker maintains an EMQX subscription, validates telemetry, writes PostgreSQL, handles a transactional command outbox and evaluates alerts. Use a managed OpenID Connect login provider with verified sessions. Start with one worker. If scaling horizontally, partition work or use shared subscriptions and retain database deduplication.

| Entity | Critical fields and rules |
|---|---|
| organizations, memberships | User, organization, role, allowed apiaries |
| apiaries, hives, colonies | Site, private coordinates, local time zone, hive identity, occupancy intervals |
| devices, installations | Provisioning status, credential reference, assignment interval, firmware |
| calibrations, tares | Version, values, scope, effective time, method, operator, equipment list |
| readings | Installation, device, boot, sequence, measured and received timestamps, values, diagnostics |
| interventions | Start/end, category, signed mass, equipment component, source and operator |
| daily_summaries | Local date, baseline, adjusted change, coverage, confidence, algorithm version |
| alerts | Rule, evidence, severity, first/last seen, acknowledgement, resolution and field outcome |
| commands, audit_log | Requesting user, target, expiry, expected version, outcome, immutable history |

Owner manages members and assignments. Technician handles commissioning, calibration and tare for assigned sites. Beekeeper logs interventions and acknowledges alerts. Viewer reads assigned dashboards. Enforce scope on every API call. Restrict location visibility separately. Revoke old credentials and close the installation when transferring ownership.

Suggested API routes include GET /apiaries/{id}/hives, GET /hives/{id}/series, POST /hives/{id}/events, POST /devices/{id}/claim, POST /devices/{id}/tare-preview, POST /devices/{id}/tare-confirm, GET /commands/{id}, and POST /alerts/{id}/ack. Browser updates can start with periodic HTTP refresh.

## 6. Interpretation rules for the field trial

Use the median of valid stable readings from 04:00–04:29 local time as a candidate daily baseline. Verify this window precedes regular flight locally. Require at least 20 valid minutes per window. Compare consecutive local days. Suppress comparisons across moves, calibration changes, uncertain clocks or unknown interventions. Show missing coverage explicitly.

Adjusted daily change = today's gross baseline − yesterday's gross baseline − sum of signed external mass changes between baselines. Do not subtract equipment again from this result. If the mass of an intervention is unknown, label that interval affected. Do not silently treat it as zero.

Worked example. The empty equipment weighs 18.00 kg. A 32.00 kg gross reading leaves 14.00 kg above tare. Yesterday's baseline was 30.50 kg. One 1.00 kg feeding was recorded. The observed increase is 1.50 kg and the adjusted change is +0.50 kg. This cannot separate nectar, stored food, bees, water or feed consumption.

| Observation | Possible meaning | Dashboard response |
|---|---|---|
| Morning dip followed by recovery | Outbound and returning foragers | Compare with recent flight days and weather |
| Rising adjusted baseline over several days | Net resource inflow | Inspect space and stores |
| Overnight decline | Water loss, respiration and consumption | Compare with previous nights, especially after large daytime gains |
| Several declining baselines | Net loss, potentially declining stores | Check food availability and weather |
| Sudden sustained loss | Swarm, equipment removal, harvest, disturbance or scale failure | Check all channels, interventions and site promptly |
| One support changes while total remains steady | Load redistribution or shifting contact | Inspect leveling and mounting |
| Similar spikes across nearby hives | Shared environmental influence or site activity | Compare rainfall, neighboring scales and field logs |

Initial engineering rules, to be tuned with field data. Flag missing telemetry after five missed minutes. Distinguish a fresh heartbeat with failed sensors from an offline board. For a rapid loss, compare stable five-minute medians before and after a step. Start a review when loss exceeds both 1 kg and five times typical short-term noise and persists for ten minutes. This is a pilot alert, not a biological threshold. Use three consecutive valid negative adjusted days beyond measured drift for a stores inspection prompt. Group repeated alerts, display evidence and record the beekeeper's conclusion.

## 7. Pilot release gates

1. Run an empty hive and fixed reference load through day/night cycles. Measure drift, repeatability and center/corner errors. Choose tolerances from the smallest change the farm needs to detect.
2. Disconnect each HX711 separately. Confirm invalid total, clear diagnostics and no false biological alert. Reboot under load and verify both calibration and tare survive.
3. Test a recorded feeding, a box addition and a known removal. Confirm gross, net and adjusted views explain each event exactly once.
4. Interrupt Wi-Fi, restart the worker, replay duplicates and reorder messages. Verify no duplicate records, freshness errors or spurious historical alarms.
5. Verify cross-account denial, QR reuse rejection, command expiry and cancellation of an old tare preview after a mass change.
6. Pilot with two or more occupied hives and an empty reference if practical. Review after 2–4 weeks, then re-evaluate across local flowering and dearth seasons. Measure false alerts per hive-week, missed known events and data completeness.

## Reading and implementation references

- [Meikle et al., within-day hive weight and foraging](https://pmc.ncbi.nlm.nih.gov/articles/PMC5965838/)
- [Meikle and Holst, continuous monitoring review](https://link.springer.com/article/10.1007/s13592-014-0298-x)
- [Breakfast Canyon study, daily hive weight curves](https://pmc.ncbi.nlm.nih.gov/articles/PMC6316558/)
- [Ethiopian regional beekeeping calendar survey](https://pmc.ncbi.nlm.nih.gov/articles/PMC11203459/)
- [Render background workers](https://render.com/docs/background-workers)
- [Render free services](https://render.com/docs/free)
- [Vercel function limits](https://vercel.com/docs/functions/limitations)
- [EMQX per-client authorization](https://docs.emqx.com/en/cloud/latest/best_practices/acl_v5.html)
- [Espressif Wi-Fi provisioning](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-reference/provisioning/wifi_provisioning.html)
