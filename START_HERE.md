# HiveScale | Engineering handoff

You are the implementation lead for HiveScale. Take the existing bench-tested four-cell beehive scale into a working cloud pilot. Start implementing in the supplied workspace after inspecting it. Deliver runnable software, automated checks and setup documentation. A plan alone is incomplete. This brief works for Codex, another coding agent or a human engineering team.

## 1. Orient yourself before changing anything

Read this file, HiveScale_Cloud_Design.md, baseline/HiveScale_Debug/HiveScale_Debug.ino, baseline/debug.html and baseline/testdebug.cjs. Inspect any existing repository instructions, branch state, changes and deployment configuration. Preserve unrelated work. If this bundle is the only input, treat its root as your project root. Preserve baseline and archive as read-only reference copies. Create the new implementation alongside them. Avoid copying Git metadata, tokens, real Wi-Fi passwords or private farm coordinates into the project.

Run these checks from the bundle root before work.

~~~sh
python3 verify_bundle.py
(cd baseline && node testdebug.cjs)
~~~

The user confirmed the debug build worked on their setup. This is a valuable field report, not a formal accuracy certification. The original AI assistant ran simulated JavaScript checks. There is no documented production cloud service, mobile app, verified full firmware build in this environment or long-term field dataset. The supplied HTML, CSS, JavaScript and SVG are the existing editable design assets. There is no separate Figma project. The original USB demo in archive/usb/dist/index.html has a simulated dashboard and works as a visual reference. The current debug.html expects ESP32 endpoints and will wait for a device if opened directly. The intermediate Wi-Fi version in archive/wifi had a calibration issue. Never use either archive as the firmware starting point.

## 2. Product and operating assumptions

A beekeeper must be able to register a scale, associate it with an apiary and hive, measure empty equipment once, see current and historical weight, record interventions and investigate abnormal changes without opening every hive. The first installation is in Ethiopia. Default the display time zone to Africa/Addis_Ababa, store UTC and support other site time zones. Use kg in the interface and integer grams on the wire. Never claim gram-level accuracy just because values are displayed to three decimals.

Confirmed requirements include four independent HX711 modules, the existing working calibration workflow, EMQX MQTT for cloud transport, authenticated dashboard, QR-based setup and a persistent empty-hive tare. Flutter with BLE is the preferred mobile provisioning route. The device must keep measuring without a phone present.

Use the following provisional choices until the owner clarifies them. Assume direct 2.4 GHz Wi-Fi, continuous power, one scale per installed hive, multiple organizations, a web dashboard and Render hosting. The EMQX edition, cloud region, pricing tier, actual power budget, auth provider, field scale capacity, mechanical arrangement after installation and commercialization are unresolved. Do not invent answers. Keep these configurable. Continue local work independently. Ask only for information needed for a specific blocked milestone.

## 3. First implementation milestone

Deliver a complete local path first. A simulated scale publishes through MQTT, the worker validates it, PostgreSQL stores it, an authorized user sees it through the API and dashboard, and a tare request returns a real simulator acknowledgement. Include at least two organizations and a deterministic 20-hive demo with healthy, gaining, declining, sudden-loss, offline and broken-cell examples. Clearly mark synthetic data. Do not hardcode dashboards to fixtures. Include a reproducible reset for the isolated demo database only.

Prefer Python FastAPI, SQLAlchemy, Alembic, PostgreSQL, a long-running Python MQTT worker, React with TypeScript and a Flutter client. Reuse compatible tooling in an existing repo. Use a local MQTT broker with the same topic permissions when the owner's EMQX is unavailable. Provide Docker Compose, versioned migrations, pinned dependencies, .env.example, a seed command, a test command, startup instructions and health endpoints. Document exact URLs and how to sign in locally. Use a secure local auth option with fail-closed production configuration. No permanent bypass flags or shared production passwords.

Suggested working directories are apps/api, apps/web, apps/mobile, services/worker, firmware/HiveScaleCloud, tools/simulator, tests, infra and docs. Share versioned schemas between components. Preserve a single uploadable .ino release artifact for the user's Arduino IDE workflow, even if its maintained source is modular.

## 4. Protect the instrument

- Target Arduino Nano ESP32 with Arduino pin numbering. C1 left rear DT D3 / SCK D2, C2 left front D5 / D4, C3 right rear D7 / D6, C4 right front D9 / D8. Keep this exact order in arrays, SVG, database diagnostics and docs. Use the bogde HX711 library.
- Preserve the Preferences namespace hive, key wifiCal, revision and four pairs of float zero and signed factor. Read the old data layout before any migration. Never erase calibration, change sign or automatically tare on restart. Add independent versioned storage for hive tare and new configuration. Guard against interrupted writes. Test migration from a fixture representing the original layout.
- Preserve the frame SVG, calibration progress, raw reading card, sample age, count, pin labels, no-data, stale and saturation diagnostics. Preserve local commissioning when the cloud is unavailable. The current /save endpoint's custom header is insufficient authentication. Protect local writes with a physically enabled, expiring authorized setup session.
- The old failure cleared all samples if any sensor stopped reporting. During calibration, only the active cell may gate readiness. Require ten distinct fresh, stable readings for each capture. Show progress and actionable reasons. A missing C4 must not block calibration of C1. Never report a valid whole-hive total with a missing support.
- For each cell take an unloaded mean, request the full known mass directly on that isolated cell, collect a loaded mean, verify removal and repeat for ten independent placements. Average the ten signed factors (loaded counts minus unloaded counts) divided by kg. Reject inconsistent or weak trials with a clear retry path. Physical isolation is required for this procedure. A shared platform distributes the load. Validate the assembled instrument at center and corners before use.
- The current firmware serves raw data and the browser performs calculations. Move measurement, quality checks, tare persistence, sampling and offline logging to the board so they work with no open browser. Cross-check firmware results against baseline JavaScript. Distinguish a new calibration from platform zero and empty hive tare. Platform correction must be applied exactly once.
- Confirm the selected Arduino core, partition layout and available RAM/flash. Test TLS, Wi-Fi and BLE together and close BLE after provisioning. Bound reconnection work, sample acquisition, flash writes and queues. Report compile size and remaining capacity. Do not claim hardware validation when only mocks ran.

## 5. Identity, provisioning and tare

Separate the unique electronics ID from physical hive ID and colony occupancy. Track installation effective dates. Assign backfilled records to the original installation. Require explicit transfer authorization before changing ownership.

Implement QR scan, manual ID fallback, selection of apiary and hive, optional GPS or manual location, proof of physical possession and authenticated pairing. Encode public device identity and format version in the visible QR. Keep a unique setup secret separate. Require a short physical pairing window. Confirm the online device against a one-time challenge before binding it. Use secure Espressif-compatible BLE provisioning. Transfer Wi-Fi credentials directly from phone to ESP32. Provide a retry flow for invalid credentials, BLE denial and network failure. Never upload Wi-Fi passwords to the cloud. If no real phone is available, deliver an isolated mock transport and list unverified hardware steps.

For web and Flutter, implement empty-hive tare as a two-stage device command. Check role and current installation. Instruct the user to place the entire empty hive including frames, floor, cover and intended equipment. Collect 60 seconds of valid stable measurements. Show the measured mass and equipment list. Require explicit confirmation against the preview token, expiry, expected configuration versions and unchanged mass. Reject an offline device or missing support. Apply once, persist, acknowledge and reconcile after reconnect. Preserve the prior version. Never retry a stale action blindly. If the colony already occupies the hive, offer change since installation and leave actual empty weight unknown.

## 6. Telemetry and reliability

Follow the detailed design and contracts/telemetry.example.json. Define and check in formal JSON schemas for telemetry, status, command, acknowledgement and durable receipt. Use hivescale/v1/devices/{device_id}/{suffix}. Authenticate each device over verified TLS and restrict MQTT topic directions. Never give browser users broker administration credentials. Use server-side authorization for commands. The worker must verify topic and payload identity and resolve the installation from trusted records.

Measure continuously, aggregate over one minute, include quality, valid seconds, range and per-cell values. Keep an independent heartbeat and last will. Distinguish server arrival from observation time. Deduplicate on device ID, boot ID and sequence. Flag unsynchronized time and retain uptime. Record missing values as null. Use QoS 1 with application-level acknowledgement after durable commit. Replay offline data in bounded batches, allowing current telemetry through. Report gaps, queue overflow and stale data. Confirm duplicates without double counting. Never retain actionable commands. Persist outbox and command history. Retry delivery with bounded backoff and idempotent command IDs. Avoid issuing live emergency alerts for old replayed events.

## 7. Dashboard and interpretation

Use the existing HiveScale visual language with warm white backgrounds, dark forest green typography, honey amber emphasis and the actual square-frame illustration. Preserve high contrast, text status alongside color, keyboard navigation, mobile touch targets and responsive layouts. Demonstrate at 390 px and desktop widths. Include loading, empty, offline, sensor-error, permission-denied and setup states.

Build the signed-in apiary overview, search and filter, hive detail, registration, tare history, activity log, alerts and diagnostics. Show gross, empty equipment mass, net contents and adjusted daily change separately. Plot daily and weekly trends, gaps, interventions, and tare changes. Display age of last valid measurement and separate time of last contact. Clicking a cell reveals its individual history. Restrict precise location access. Avoid public map tiles that disclose private coordinates without an explicit decision.

Use the design's suggested pre-flight window as an adjustable pilot default. Keep measured values, inferred interpretations and beekeeper-confirmed outcomes distinct. Record feed, harvest, box changes, relocation, inspections and colony events with signed mass or explicit unknown. Avoid counting a box change twice. Label contaminated intervals. Negative net is a diagnostic signal. Do not silently clamp it to zero. Treat rapid loss as an inspection prompt. Validate thresholds with Ethiopian field data. Do not diagnose disease, certify a swarm or equate contents with extractable honey.

## 8. Delivery order and verification

1. Preserve baseline and write a short inventory and decision log. Build the development environment, contracts, migrations and test harness.
2. Complete the first milestone end to end. Verify cross-organization denial, real broker traffic and database-backed UI. Include screenshots if browser execution is available.
3. Implement the device changes in a separate firmware project. Reuse the existing calibration UI. Compile with the target toolchain if available. Add a manual bench checklist for missing hardware.
4. Integrate Flutter provisioning and the web claim and tare flows. Exercise rejected, expired and replayed requests, duplicate claims and loss of connectivity during setup.
5. Add daily summaries, intervention adjustments, alert lifecycle and field validation tools. Prepare a Render deployment configuration for the API, worker and database, plus EMQX permission examples, secret inventory, backup and rollback instructions. Keep infrastructure definitions separate from live deployment.
6. Run the acceptance cases in contracts/acceptance.md. Record each result as passed, failed, simulated or blocked with exact evidence. Resolve failures you can reproduce. Continue independent tasks if access is missing.

Do not create paid resources, change live EMQX rules, publish a public deployment, overwrite a real board or migrate production data without owner authorization. Request secrets through an appropriate secret manager. Never ask the owner to paste admin credentials into chat. Confirm actual access at execution time. No external account access is included with this bundle.

Finish with a concise summary of implemented and pending features, exact local start and test commands, changes to the existing device workflow, evidence of the simulator-to-dashboard path, known risks and the next concrete owner action if required. Keep docs/STATUS.md and docs/DECISIONS.md current so another engineer can continue without this conversation. If a session ends early, leave a runnable checkpoint and identify the next incomplete acceptance test.
