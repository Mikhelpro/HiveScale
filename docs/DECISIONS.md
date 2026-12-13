# Decisions

Newest last. "Pilot" means easy to change and waiting for field data or the owner.

## Inventory of the handoff

- `baseline/HiveScale_Debug`: the working firmware. It serves raw counts, the browser calibrates and calculates.
- `baseline/debug.html`, `testdebug.cjs`: the same page and its test. `archive/usb`, `archive/wifi`: older, reference only.
- `contracts`: the example message and 18 acceptance cases. Schemas were added in `contracts/schemas`.
- No repository history, board, broker access or cloud access was included.

## Server

1. **FastAPI, PostgreSQL, one worker, React**, as the handoff prefers. The API serves the dashboard, so there is one origin and no CORS.
2. **The server decides which hive a reading belongs to.** A reading that names another installation is stored unassigned, never guessed.
3. **Receipt only after the database commit.** Duplicates are recognised by device, boot and sequence, and get a receipt too.
4. **Net weight is calculated when shown**, from the tare version in the reading plus recorded dry equipment. Negative net is shown.
5. **Tare belongs to an installation.** Moving a scale starts without an empty weight.
6. **Commands are never resent after they expire.** A confirm without an answer is `unconfirmed` until the board's status settles it.
7. **Claim proof**: the board signs a one-time challenge with a key derived from its setup code, during the button window.
   The QR code holds only the public id.
8. **Sign-in**: local passwords work only with `HIVESCALE_ENV=development`. Otherwise OIDC is required and startup fails without it.
9. **Daily baseline (pilot)**: median of 04:00 to 04:29 apiary time, at least 20 valid minutes. Days that cannot be compared say why.
10. **Alerts (pilot)**: sudden loss above 1 kg and five times the noise for 10 minutes, not for data older than an hour.
    Three losing days above 100 g each. A missing morning is skipped.
11. **No map tiles.** Exact coordinates need a separate permission.
12. **Development broker**: `aedes` with TLS, because Docker cannot run here. It reads the same credentials table as the EMQX example.

## Firmware

13. **Calibration storage is untouched.** `hive/wifiCal` keeps its 36 bytes and is only read at start. Saving a new calibration
    first copies the old one to `calPrev`. The tare uses new keys in two alternating slots.
14. **Calibration runs on the board** with the baseline's limits and messages, and is compared with the baseline JavaScript in tests.
15. **Sensors have their own task**, so a slow network cannot pause them. Whole totals need all four supports in the same seconds.
16. **Offline queue**: 1 MB ring at the start of the `ffat` partition, 7,936 minutes or 5.5 days. It is used raw, without a file
    system, so a power cut cannot damage a directory. **Any files in that partition are lost.** The baseline does not use it.
17. **Setup button on D10 to GND.** The Nano ESP32 has no free user button. Pairing, Bluetooth and local changes need it.
18. **Local changes need the button and the setup code.** Each request is signed with a one-time value. `X-Hive: 1` alone is no longer accepted.
19. **Identity is written once over USB**, never compiled in. No secret is in the `.ino`.
20. **The board trusts one CA certificate** stored with its identity, and checks the broker's name.
21. **Wi-Fi survives the upgrade.** The old sketch let the board store its network, and the new one starts with it.

22. **The two Wi-Fi lines are back** in the sketch, at the owner's request to stay with the old workflow. They are applied once per change,
    so a network set later by phone is not overwritten at each start.

## Reaching real users

23. **The phone app is the installable dashboard.** With Wi-Fi in the sketch, nothing needs the native app. It stays for Bluetooth setup later.
24. **Home trial** (`dev.py trial`): one real scale against this computer, with its own empty database. It listens on one private
    address only and refuses a public one. The first version did not: on 2026-12-12 it listened on this laptop's public address
    for about 20 seconds during a test, with an empty database and a random password.
25. **EMQX Serverless is the proposed start** (free, TLS only, per-user topic rules). It cannot read our credentials table, so each
    board is added there by hand. Change to Dedicated or self-hosting when that becomes a burden.
26. ~~Render: smallest paid sizes~~. Replaced by 28.
27. **Email and password sign-in in production**, the owner's decision for the prototype (2026-12-13). Replaces 8 for now.
    Argon2 hashes, https only, 8 attempts per 10 minutes per address and email. No self sign-up and no email: an owner
    creates people and hands over a temporary password, shown once. An owner can reset only people who belong to no other
    organization, so one organization cannot take over an account another depends on. OIDC still works with `HIVESCALE_AUTH_MODE=oidc`.
28. **Render and EMQX free plans**, the owner's decision (2026-12-13). Render's free plan has no workers, shell or pre-deploy
    step, so `hivescale-serve` runs migrations, keeps the worker running as a child process and serves the API in one service.
    Operator commands run from the owner's computer (`dev.py online`). The free database expires after 30 days, see the guide.
    The API ignores forwarded addresses, which can be forged, so sign-in limits apply per email for everyone behind Render's proxy.

## Open, for the owner

- Before real data: a paid or another lasting database (28). Domain, backup retention, a sign-in provider later.
- Scale capacity, mechanical arrangement in the field, power budget (the firmware assumes continuous power).
- Whether D10 is free in the enclosure for the setup button.
- Who stores the setup codes, and whether the product will be sold.
