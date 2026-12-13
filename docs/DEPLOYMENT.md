# Deployment guide

Do part 1 first. It is free, needs no accounts and proves the board. Part 2 puts the same board online.

| | Part 1: home trial | Part 2: online |
|---|---|---|
| Works from | The same Wi-Fi as this computer | Anywhere |
| This computer | Must stay on | Not needed |
| Cost | None | Free, with the limits in part 2 |
| Tried so far | With a pretend scale, not a board | Not yet |

## Part 1. One real scale at home

You need: the Nano ESP32 with its four sensors, a USB cable, a Wi-Fi router or phone hotspot shared by the computer,
the board and the phone (2.4 GHz), and a piece of wire.

### 1.1 Save the old calibration

1. While the old sketch runs, open `http://ADDRESS-OF-THE-BOARD/data`. Save the page or take a photo.
   `rev` and the four pairs in `cfg` are the calibration.
2. Keep your filled-in `HiveScale_Debug.ino`. Uploading it again is the way back.

Use a spare board if you have one. This firmware has not run on a board yet.

### 1.2 Upload the new firmware

1. Copy the folder `firmware/release/HiveScaleCloud` to `Documents/Arduino`. Edit the copy, so your Wi-Fi password never
   gets into the project.
2. Arduino IDE, Boards Manager: "Arduino ESP32 Boards" by Arduino. Version 2.0.18-arduino.5 was used here.
   Library Manager: "HX711 Arduino Library" by Bogdan Necula.
3. Open the copy and fill in the two Wi-Fi lines at the top, as in the old sketch.
4. Tools: board "Arduino Nano ESP32", pin numbering "By Arduino pin", partition scheme "With FAT partition (default)".
   If there is an option to erase the flash, keep it off. **Erasing the flash deletes the calibration.**
5. Upload, then open the Serial Monitor at 115200 baud, line ending "New Line". Send:

   ```
   HIVESCALE calibration
   ```

6. Compare the revision and all four pairs with step 1.1. They must be the same.
   If it says that nothing is stored or readable, **do not calibrate**. Upload the old sketch, check `/data`, and report it.

The local page at the board's address works from here on, without any account. Nothing is zeroed by the upload.

### 1.3 Start the server on this computer

Skip the first command if `setup` has already been run here.

```powershell
python tools/dev.py setup
```

```powershell
python tools/dev.py trial
```

It asks for your email address and a new password. The trial has its own empty database, without demo data.

```powershell
python tools/dev.py scale HS-0001
```

Write down the setup code it prints. Then start everything and leave the window open:

```powershell
python tools/dev.py up --trial
```

- It prints the address to open, such as `http://192.168.1.20:8000`.
- If Windows asks about network access for Python and Node.js, allow it for the network you are on.
- If it says the address is not a home network address, this computer is connected straight to the internet.
  Connect it through a router or a phone hotspot. The trial refuses to start otherwise, because it would be public.
- Reserve the computer's address in the router. If it changes, run `python tools/dev.py scale HS-0001 --replace` and repeat 1.4.

### 1.4 Give the board its identity

1. Open `.local/HS-0001.txt` and copy its single long line.
2. Paste it in the Serial Monitor and send it. The answer must be "Identity stored. Restarting."
3. Delete the file. It holds the board's password.

### 1.5 Register the scale

1. Open the printed address and sign in. Create an apiary and a hive.
2. Connect D10 to GND for about a second with the wire, then let go. The light blinks: pairing is open for ten minutes.
   Holding it for five seconds starts Bluetooth setup instead.
3. Scales, Register: `HS-0001`, the setup code, your hive. Tick the box if the hive already holds bees.
4. The first weight appears within about two minutes. With an empty hive, do the empty-hive weighing next.

### 1.6 Check it

Work through the bench checklist in [FIRMWARE.md](FIRMWARE.md). The most important ones: restart under load, known
weights at the center and corners, two hours without Wi-Fi. Do not put the board in the field or online before they pass.

## The app on your phone

The dashboard is the app. It covers registration, empty-hive weighing, work records, weights and alerts.

- Android, Chrome: open the address, menu, "Add to Home screen" or "Install".
- iPhone, Safari: open the address, Share, "Add to Home Screen".

In part 1 this is a shortcut that works on your Wi-Fi only. In part 2 it installs like an app and works anywhere.

There is also a native app in `apps/mobile`, meant for sending Wi-Fi to a board over Bluetooth. It is not ready: its
Bluetooth is simulated. You do not need it, because the Wi-Fi is in the sketch.

## Part 2. Online, on free plans

Nothing here has been created yet. You create the accounts yourself. Everyone signs in with email and password.

| Service | For | Free plan, checked 2026-12-12 |
|---|---|---|
| GitHub, private repository | Where Render reads the code | Free |
| EMQX Serverless | MQTT broker | 1 million session minutes and 1 GB a month. Spend limit 0 means it stops instead of charging |
| Render | One web service with the dashboard, the worker and database updates, plus PostgreSQL | Free |

What the free plans mean for you:

- **The database is deleted after about six weeks.** A free Render database expires 30 days after it is created and is deleted
  14 days later, with no backups. Before day 30 choose: upgrade it (USD 6 a month, keeps everything), or start a new one
  and lose the readings (2.7). Render sends an email before both dates.
- **The website sleeps** after 15 minutes without visitors. The first visit then takes about a minute. While it sleeps,
  readings wait on the boards (up to 5.5 days) and arrive when it wakes, so alerts come late. 2.6 keeps it awake.
- 1 GB of database space, enough for about 15 boards for the 30 days (measured here: about 60 MB per board and month). One board uses 43,200 EMQX session minutes a month,
  so the free quota fits about 20 boards and the worker.
- EMQX stops a deployment that has had no connection for 30 days, and may delete it 30 days later.

### 2.1 Code

Put the project in a private GitHub repository. `.env` and `.local` must not be in it. `.gitignore` already excludes them.

### 2.2 EMQX

1. At cloud.emqx.com create a Serverless deployment, **spend limit 0**, in Europe if you can (Render runs in Frankfurt).
   Note its address (`….emqxsl.com`). The port is 8883.
2. Access Control, Authentication: add the user `svc-worker` with a long random password from a password manager.
3. Access Control, Authorization, tab Username, all for `svc-worker`, all Allow:

   | Topic | Action |
   |---|---|
   | `hivescale/v1/devices/+/telemetry` | Subscribe |
   | `hivescale/v1/devices/+/status` | Subscribe |
   | `hivescale/v1/devices/+/ack` | Subscribe |
   | `hivescale/v1/devices/+/command` | Publish |
   | `hivescale/v1/devices/+/receipt` | Publish |

4. Tab All Users. Type `${username}` exactly like this:

   | Topic | Action | Permission |
   |---|---|---|
   | `hivescale/v1/devices/${username}/telemetry` | Publish | Allow |
   | `hivescale/v1/devices/${username}/status` | Publish | Allow |
   | `hivescale/v1/devices/${username}/ack` | Publish | Allow |
   | `hivescale/v1/devices/${username}/command` | Subscribe | Allow |
   | `hivescale/v1/devices/${username}/receipt` | Subscribe | Allow |
   | `#` | Publish and Subscribe | Deny, below all others |

5. **Test the rules before connecting a board.** Add a user `HS-TEST`. With the free program MQTTX, signed in as `HS-TEST`:
   subscribing to `hivescale/v1/devices/HS-TEST/command` must work, and to `hivescale/v1/devices/HS-0001/command` and `#`
   must fail. If not, fix the rules first. Then delete `HS-TEST`.

### 2.3 Render

1. Create a Render account (Hobby, no card needed for free services). New, Blueprint, choose the repository,
   Blueprint Path `infra/render.yaml`. It creates the web service `hivescale` and the database `hivescale-db`, both free,
   in Frankfurt. The region cannot be changed later. To use another, edit both `region` lines first.
2. Fill in what it asks for, only in Render's own form:

   | Name | Value |
   |---|---|
   | `HIVESCALE_PUBLIC_URL` | `https://hivescale.onrender.com`, or what Render shows for the service. No slash at the end |
   | `HIVESCALE_MQTT_HOST` | EMQX address, without port |
   | `HIVESCALE_MQTT_PASSWORD` | Password of `svc-worker` |

3. Wait for the first deploy. If the real address differs from what you entered, correct `HIVESCALE_PUBLIC_URL`.
4. `https://YOUR-ADDRESS/readyz` must show database, worker and mqtt as true. The service updates its database by itself at each start.

### 2.4 Your account

The free plan has no shell, so this runs on this computer against the online database.

1. Render, `hivescale-db`, Networking (Access Control): add your current IP address. Copy the **External Database URL**.
2. In the project folder:

   ```powershell
   python tools/dev.py online create-org --name "My apiary" --owner-email you@example.com --owner-name "Your name"
   ```

   ```powershell
   python tools/dev.py online set-password you@example.com
   ```

   Each asks for the database URL. Paste it; it is not shown or stored. The second asks for your new password twice.
3. Remove your IP address from the database again.
4. Sign in at your Render address. Put it on your phone's home screen as described above.

Other people: People, Invite person. You get a temporary password to hand over in person or by phone. They change it
under Password. A forgotten password: People, New password. Sign-ins last 7 days.

### 2.5 Move the board online

1. Add your IP to the database again, then:

   ```powershell
   python tools/dev.py online provision-device HS-0001 --serial-file - --broker YOUR-ADDRESS.emqxsl.com:8883
   ```

   Add `--replace` to give a scale that is already in this database new secrets. It prints the setup code and one long line.
   Write the code down. Remove your IP address afterwards.
2. In EMQX, Authentication, add the user `HS-0001`. Its password is the value of `mqtt_password` in that line.
3. Send the line to the board as in 1.4, and clear the PowerShell window. Register the scale as in 1.5, at the online address.
   Calibration stays on the board. Weights recorded in the trial stay in the trial, and the empty hive is weighed again.
4. Repeat for each scale: HS-0002, HS-0003 and so on.

### 2.6 Keep it awake (optional)

Create a free monitor at a service such as UptimeRobot that opens `https://YOUR-ADDRESS/healthz` every 10 minutes.
It also emails you when the site is down. One service running all month uses about 744 of Render's 750 free hours, so do
not run a second free web service in the same Render account.

### 2.7 Before day 30

- **Keep the data:** `hivescale-db`, upgrade to the smallest paid plan. Nothing else changes.
- **Start fresh, free:** delete `hivescale-db`, create a new free database with the same name and region, and copy its
  internal URL into `HIVESCALE_DATABASE_URL` of the service. Then repeat 2.4, and 2.5 for every scale. Boards keep their calibration. Readings, hives and work records are lost.

Copying the data across needs PostgreSQL 16 client programs on this computer; the ones here are version 12. Ask for help
if you want that.

## If something does not work

| What you see | Check |
|---|---|
| Serial Monitor: no Wi-Fi | The two lines, 2.4 GHz. Correct them and upload again |
| "Identity refused" | The whole line must be sent, starting with `HIVESCALE {`, with line ending "New Line" |
| Registering fails or runs out of time | D10 touched within ten minutes? Board online? Same network, firewall allowed? |
| `mqtt` is false in `/readyz` | Host without port, password of `svc-worker`. Render logs show "worker stopped" with the reason |
| Page takes a minute to open | The free service was asleep. See 2.6 |
| `dev.py online` cannot connect | Your IP address is not in the database's Networking list, or it changed |
| Local page works, dashboard shows no weight | All four sensors must report. Then check the board's status under Scales |
| You want the old system back | Upload the old sketch with its Wi-Fi lines. It reads the same calibration |
