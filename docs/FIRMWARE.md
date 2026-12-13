# Firmware

Edit `firmware/HiveScaleCloud`, then run `python firmware/build.py --compile`. Upload
`firmware/release/HiveScaleCloud/HiveScaleCloud.ino` with the Arduino IDE: board Arduino Nano ESP32, pin numbering "By Arduino pin",
partition scheme "With FAT partition". One library is needed: HX711 Arduino Library by Bogdan Necula (0.7.5 was used).

**Not yet run on a board.** Use a spare board first, and save the calibration numbers of the working one before touching it.

## What changes for the person using the device

| Before | Now |
|---|---|
| Wi-Fi name and password typed into the sketch | The same two lines still work. Bluetooth setup is an alternative for boards without them |
| Browser must stay open during calibration | The board keeps the progress |
| Anyone on the Wi-Fi can save a calibration | Press the setup button, then enter the setup code |
| Weight visible only on the local page | Local page still works, also without the cloud. The cloud gets one reading a minute |
| Nothing kept while offline | 5.5 days kept on the board |

Calibration values, pins and sensor order are the same. Nothing is zeroed at start.

It is based on `HiveScale_Debug.ino`. The owner's copy of that file, sent on 2026-12-12, is byte for byte the protected baseline.
A test compiles the old sketch's own calibration struct and validity rule, and checks that the new code reads the same values.
`HIVESCALE calibration` over USB prints what is stored. Edit a copy of the release file outside the project, because it holds your Wi-Fi password.

## Wiring added

A momentary button between D10 and GND. Short press: ten minutes for pairing and local changes, and Bluetooth setup if no Wi-Fi is
stored. Hold five seconds: Bluetooth setup to change the Wi-Fi. The built-in light blinks while the window is open.

## Give a board its identity

Step by step for the owner: [DEPLOYMENT.md](DEPLOYMENT.md). A board that exists already gets new secrets with `--replace`.

1. `hivescale provision-device HS-0022 --serial-file hs-0022.txt --broker HOST:8883 --ca ca.pem`. It prints the setup code once.
2. Send the single line in that file to the board over USB at 115200 baud, then delete the file.
3. Print the QR text on the outside and the setup code on a separate protected label.

A board without an identity still measures and serves its page. It makes its own setup code: send `HIVESCALE label` over USB to read it.

## Bench checklist

Record date, board, core version and result for each line. Stop at the first surprise.

1. Old firmware: write down `/data` (revision and all four pairs). Upload the new file. The pairs must be identical.
2. With a load on the platform, restart five times. No zeroing, same pairs, same weight.
3. Unplug C4 and calibrate C1. C1 finishes. The page shows "No data" on C4 and no total.
4. Try to record two placements without lifting the mass. The second is refused. An inverted sensor keeps its negative factor.
5. Without the button, a change is refused. With the button and a wrong code, refused. After ten idle minutes, refused.
6. Bluetooth: new Wi-Fi from a phone. Wrong password, then the right one. Walk away halfway and repeat.
7. Serial log and free memory with Bluetooth, Wi-Fi and TLS together, then after Bluetooth closes. No restart in 24 hours.
8. Broker with a wrong certificate or a wrong name: the board must not connect.
9. Register the scale from the web. Press the button only when asked, and once without pressing it.
10. Tare an empty hive. Repeat with a mass change before confirming, with Wi-Fi cut after confirming, and with power cut while saving.
11. Switch the router off for two hours, cut the power once, then restore. Every minute arrives once, under its original time.
12. Start without internet time. Readings are labelled, not placed at a false time.
13. Acceptance 18: center and corner masses, then a fixed load for several days and nights. Note each in a CSV and run
    `hivescale validate-scale HS-0022 placements.csv`. The format is described in `apps/api/hivescale/validation.py`.

To go back, upload the baseline file with its two Wi-Fi lines filled in. It reads the same calibration.
