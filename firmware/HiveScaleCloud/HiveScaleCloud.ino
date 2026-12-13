// HiveScale Cloud | Arduino Nano ESP32, Tools > Pin Numbering > By Arduino pin, Partition Scheme > With FAT
// Needs one library: HX711 Arduino Library by Bogdan Necula (bogde).
// Based on HiveScale_Debug.ino. It reads the calibration that sketch stored on the board (hive/wifiCal) and
// changes it only when you save a new one. See docs/FIRMWARE.md and docs/DEPLOYMENT.md.
//
// Wi-Fi: edit these two lines as before, or leave them alone. Left alone, the board uses the network it already
// knows, or the one sent by phone. Edited lines are applied once, so a later change by phone is kept.
// Do not share or commit this file with a real password in it. No cloud secret belongs here at all.
const char* ssid = "YOUR_WIFI_SSID";
const char* password = "YOUR_WIFI_PASSWORD";
//
// Setup button: momentary switch between D10 and GND. A wire touched to GND for a moment does the same.
//   short press   allow pairing and local changes for ten minutes. Also opens Bluetooth setup if no Wi-Fi is stored
//   hold 5 s      open Bluetooth setup to change the Wi-Fi. The stored Wi-Fi stays until a new one is received
#include <Arduino.h>
#include <HX711.h>
#include <Preferences.h>
#include <WebServer.h>
#include <WiFi.h>
#include <cJSON.h>
#include <esp_bt.h>
#include <esp_ota_ops.h>
#include <esp_partition.h>
#include <esp_task_wdt.h>
#include <esp_wifi.h>
#include <mqtt_client.h>
#include <wifi_provisioning/manager.h>
#include <wifi_provisioning/scheme_ble.h>
#include "core.h"
#include "page.h"

#define FIRMWARE "cloud-1"
static const uint8_t DT_PINS[4] = {3, 5, 7, 9};  // left rear, left front, right rear, right front
static const uint8_t SCK_PINS[4] = {2, 4, 6, 8};
static const uint8_t SETUP_BUTTON = 10;
static const uint32_t SETUP_WINDOW_MS = 600000;
static const uint32_t QUEUE_SECTORS = 256;  // 1 MB, 7936 minutes, 5.5 days

namespace board {
using namespace hive;

struct Nvs : Store {
  Preferences p; bool ok = false;
  size_t get(const char* key, void* to, size_t size) override {
    size_t n = ok ? p.getBytesLength(key) : 0;
    return n && n <= size ? p.getBytes(key, to, size) : n;
  }
  bool put(const char* key, const void* from, size_t size) override { return ok && p.putBytes(key, from, size) == size; }
} nvs;

struct Partition : Flash {
  const esp_partition_t* part = nullptr;
  bool read(uint32_t at, void* to, size_t n) override { return part && esp_partition_read(part, at, to, n) == ESP_OK; }
  bool write(uint32_t at, const void* from, size_t n) override { return part && esp_partition_write(part, at, from, n) == ESP_OK; }
  bool erase(uint32_t s) override { return part && esp_partition_erase_range(part, s * 4096, 4096) == ESP_OK; }
} flash;

// Written once at the bench over USB. Identity and broker access, never Wi-Fi.
struct Identity { char id[24], password[96], code[24], host[96], ca[2400]; uint16_t port; } who = {};

HX711 scales[4];
WebServer server(80);
Queue queue(flash, QUEUE_SECTORS);
Calibration cal = {};
Commander commander(nvs, cal);
Calibrator calibrator;
Cell cells[4];
SemaphoreHandle_t guard;       // protects cal, commander, calibrator and cells between the two tasks
QueueHandle_t minutes, acks, inbox;
uint8_t bootId[16]; char boot[37], topicRoot[48], will[160];
bool calibrationReadable = true;

struct Locked { Locked() { xSemaphoreTake(guard, portMAX_DELAY); } ~Locked() { xSemaphoreGive(guard); } };
struct Message { char* body; bool receipt; };

uint32_t unixNow() { time_t t = time(nullptr); return t > 1750000000 ? (uint32_t)t : 0; }
uint32_t uptime() { return (uint32_t)(esp_timer_get_time() / 1000000); }
void randomBytes(uint8_t* p, size_t n) { esp_fill_random(p, n); }

// --- acquisition. Its own task, so a slow network or web client never pauses the sensors ---------------------

void acquire(void*) {
  Minute minute; uint32_t seq = 0, tick = millis() + 1000;
  esp_task_wdt_add(nullptr);
  for (;;) {
    esp_task_wdt_reset();
    for (int i = 0; i < 4; ++i) {
      if (!scales[i].is_ready()) continue;
      int32_t raw = scales[i].read();
      Locked lock;
      cells[i].add(raw, millis()); calibrator.sample(i, raw, millis());
    }
    if ((int32_t)(millis() - tick) >= 0) {
      tick += 1000;
      Ack ack; bool answer = false, closed = false; Record r = {};
      {
        Locked lock;
        uint32_t ms = millis();
        calibrator.tick(cells[calibrator.cell & 3].fault(ms), ms);
        Second s = closeSecond(cells, cal, ms);
        bool calibrating = calibrator.mode != Calibrator::IDLE;
        if (calibrating) s.whole = false;  // nobody may tare a hive while a sensor is being calibrated
        minute.add(s, cal.revision, calibrating);
        answer = commander.second(s, unixNow(), ack);
        if (minute.full()) {
          minute.close(r); closed = true;
          memcpy(r.boot, bootId, 16); r.seq = ++seq; r.observed = unixNow(); r.uptime = uptime();
          r.calibration = cal.revision; r.tare = commander.tare.version; strcpy(r.installation, commander.installation);
        }
      }
      if (answer) xQueueSend(acks, &ack, 0);
      if (closed) { r.rssi = WiFi.isConnected() ? WiFi.RSSI() : 0; xQueueSend(minutes, &r, 0); }
    }
    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

// --- MQTT ------------------------------------------------------------------------------------------------

esp_mqtt_client_handle_t mqtt = nullptr;
volatile bool mqttUp = false, mqttFresh = false;

void topic(char out[80], const char* suffix) { snprintf(out, 80, "%s%s", topicRoot, suffix); }

// Enqueue never blocks on the network. QoS 1, held in RAM by the client until the broker confirms it.
bool publish(const char* suffix, const char* body, bool retain = false) {
  char t[80]; topic(t, suffix);
  return mqttUp && esp_mqtt_client_enqueue(mqtt, t, body, 0, 1, retain, true) >= 0;
}

void mqttEvent(void*, esp_event_base_t, int32_t id, void* data) {  // runs in the MQTT task: only hand over
  auto* e = (esp_mqtt_event_handle_t)data;
  if (id == MQTT_EVENT_CONNECTED) {
    char t[80];
    topic(t, "command"); esp_mqtt_client_subscribe(mqtt, t, 1);
    topic(t, "receipt"); esp_mqtt_client_subscribe(mqtt, t, 1);
    mqttUp = mqttFresh = true;
  } else if (id == MQTT_EVENT_DISCONNECTED) {
    mqttUp = false;
  } else if (id == MQTT_EVENT_DATA) {
    bool receipt = e->topic_len > 8 && !strncmp(e->topic + e->topic_len - 8, "/receipt", 8);
    if (e->current_data_offset || e->data_len != e->total_data_len || e->data_len > 2048) return;
    if (e->retain) return;  // a retained command is never valid
    Message m = {(char*)malloc(e->data_len + 1), receipt};
    if (!m.body) return;
    memcpy(m.body, e->data, e->data_len); m.body[e->data_len] = 0;
    if (xQueueSend(inbox, &m, 0) != pdTRUE) free(m.body);  // the cloud repeats commands, the board repeats records
  }
}

void mqttBegin() {
  if (mqtt || !*who.id || !*who.host || !*who.ca) return;
  static char willTopic[80]; topic(willTopic, "status");
  snprintf(will, sizeof will, "{\"schema\":1,\"device_id\":\"%s\",\"boot_id\":\"%s\",\"online\":false}", who.id, boot);
  esp_mqtt_client_config_t c = {};
  c.host = who.host; c.port = who.port; c.transport = MQTT_TRANSPORT_OVER_SSL; c.cert_pem = who.ca;  // host name is checked too
  c.client_id = c.username = who.id; c.password = who.password;
  c.lwt_topic = willTopic; c.lwt_msg = will; c.lwt_qos = 1; c.lwt_retain = 1;
  c.keepalive = 30; c.buffer_size = 2048; c.reconnect_timeout_ms = 15000 + esp_random() % 15000; c.task_stack = 8192;
  mqtt = esp_mqtt_client_init(&c);
  esp_mqtt_client_register_event(mqtt, MQTT_EVENT_ANY, mqttEvent, nullptr);
  esp_mqtt_client_start(mqtt);
}

void sendAck(const Ack& a) { static char body[900]; if (ackJson(a, who.id, boot, body, sizeof body)) publish("ack", body); }

const char* text(cJSON* o, const char* name) { cJSON* x = cJSON_GetObjectItemCaseSensitive(o, name); return cJSON_IsString(x) ? x->valuestring : ""; }
uint32_t number(cJSON* o, const char* name) { cJSON* x = cJSON_GetObjectItemCaseSensitive(o, name); return cJSON_IsNumber(x) && x->valuedouble >= 0 ? (uint32_t)x->valuedouble : ~0u; }
template <size_t N> bool copy(char (&to)[N], const char* from) { if (strlen(from) >= N) return false; strcpy(to, from); return true; }

void onCommand(cJSON* j) {
  if (strcmp(text(j, "device_id"), who.id) || number(j, "schema") != 1) return;
  Command c; cJSON* p = cJSON_GetObjectItemCaseSensitive(j, "params");
  if (!plainId(text(j, "command_id"), sizeof c.id)) return;
  strcpy(c.id, text(j, "command_id"));
  const char* t = text(j, "type");
  for (auto k : {Command::PREVIEW, Command::CONFIRM, Command::INSTALL, Command::CLAIM}) if (!strcmp(t, Command::name(k))) c.type = k;
  if (c.type == Command::UNKNOWN) return;  // the cloud lets an unanswered command expire
  bool fits = copy(c.installation, text(j, "installation_id")) && copy(c.target, text(p, "installation_id"))
    && copy(c.token, c.type == Command::CLAIM ? text(p, "nonce") : text(p, "preview_token"));
  if (!fits) return;
  c.expires = parseIso(text(j, "expires_at"));
  c.calibration = number(p, "calibration_version"); c.tare = number(p, "expected_tare_version");
  Ack a; bool answer;
  { Locked lock; answer = commander.handle(c, unixNow(), millis(), a); }
  if (answer) sendAck(a);
}

// --- delivery: newest reading first, then history in small batches. Deleted only on the cloud's receipt -------

struct Flight { uint32_t at = Queue::NOWHERE, seq = 0, sent = 0; uint8_t boot[16]; } flights[8];

bool flying(uint32_t at) { for (Flight& f : flights) if (f.at == at) { if (millis() - f.sent < 30000) return true; f.at = Queue::NOWHERE; } return false; }

bool launch(uint32_t at, const Record& r) {
  static char body[900];
  for (Flight& f : flights) if (f.at == Queue::NOWHERE) {
    if (!telemetryJson(r, who.id, FIRMWARE, body, sizeof body) || !publish("telemetry", body)) return false;
    f.at = at; f.seq = r.seq; f.sent = millis(); memcpy(f.boot, r.boot, 16);
    return true;
  }
  return false;
}

void onReceipt(cJSON* j) {
  const char* b = text(j, "boot_id"); uint32_t seq = number(j, "seq"); char id[37];
  for (Flight& f : flights) {
    if (f.at == Queue::NOWHERE || f.seq != seq) continue;
    uuidText(f.boot, id);
    if (strcmp(id, b)) continue;
    Record r;  // the ring may have reused this place since the record was sent
    if (queue.next(f.at, r) == f.at && r.seq == seq && !memcmp(r.boot, f.boot, 16)) queue.done(f.at);
    f.at = Queue::NOWHERE;
  }
}

void deliver() {
  static uint32_t paused = 0;
  Record r;
  while (xQueueReceive(minutes, &r, 0) == pdTRUE) {
    uint32_t at = queue.push(r);
    if (at == Queue::NOWHERE) { Serial.println("Storage failed, sending without a copy"); static char body[900]; if (telemetryJson(r, who.id, FIRMWARE, body, sizeof body)) publish("telemetry", body); }
    else if (mqttUp) launch(at, r);
  }
  if (!mqttUp || millis() - paused < 500) return;
  paused = millis();
  uint32_t at = queue.first();
  for (int k = 0; k < 4; ++k) {  // keep room for the live record
    at = queue.next(at, r);
    if (at == Queue::NOWHERE) return;
    if (!flying(at) && !launch(at, r)) return;
    at = queue.after(at);
  }
}

const char* resetReason() {
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON: return "power on"; case ESP_RST_SW: return "software"; case ESP_RST_PANIC: return "crash";
    case ESP_RST_INT_WDT: case ESP_RST_TASK_WDT: case ESP_RST_WDT: return "watchdog"; case ESP_RST_BROWNOUT: return "low voltage"; default: return "other";
  }
}

void sendStatus() {
  static char body[1400]; Text t(body, sizeof body); Locked lock; uint32_t ms = millis();
  t.f("{\"schema\":1,\"device_id\":\"%s\",\"boot_id\":\"%s\",\"online\":true,\"sent_at\":", who.id, boot); iso(t, unixNow());
  t.f(",\"uptime_s\":%lu,\"firmware\":\"%s\",\"reset_reason\":\"%s\",\"rssi_dbm\":%d,\"installation_id\":", (unsigned long)uptime(), FIRMWARE, resetReason(), WiFi.RSSI()).str(commander.installation);
  t.f(",\"queue_depth\":%lu,\"queue_dropped\":%lu,\"pairing_open\":%s,\"calibration\":", (unsigned long)queue.pending, (unsigned long)queue.dropped, commander.pairingOpen(ms) ? "true" : "false");
  if (!cal.revision) t.f("null"); else {
    t.f("{\"version\":%lu,\"pairs\":[", (unsigned long)cal.revision);
    for (int i = 0; i < 4; ++i) t.f("%s[%.4f,%.7f]", i ? "," : "", cal.pair[i][0], cal.pair[i][1]);
    t.f("]}");
  }
  const Tare& q = commander.tare;
  t.f(",\"tare\":{\"version\":%lu,\"mass_g\":", (unsigned long)q.version).num(q.version ? q.mass : NONE).f(",\"command_id\":").str(q.command).f(",\"installation_id\":").str(q.installation);
  t.f(",\"applied_at\":"); iso(t, q.applied); t.f("},\"cells\":[");
  for (int i = 0; i < 4; ++i) {
    const Cell& c = cells[i]; Fault f = c.fault(ms);
    t.f("%s{\"raw\":", i ? "," : "").num(c.count ? c.raw : NONE).f(",\"age_ms\":").num(c.count ? (int32_t)min<uint32_t>(ms - c.seen, 2000000000) : NONE);
    t.f(",\"spread\":").num(c.spread()).f(",\"count\":%lu,\"fault\":", (unsigned long)(c.count & 0x7fffffff)).str(faultText(f)).f("}");
  }
  t.f("]}");
  if (t.ok) publish("status", body, true);
}

// --- setup window, Bluetooth Wi-Fi setup -------------------------------------------------------------------

uint32_t windowEnds = 0, windowLimit = 0; bool windowOpen = false, bleOn = false, bleGone = false;
char nonce[33] = "";

void newNonce() { uint8_t b[16]; randomBytes(b, 16); hex(b, 16, nonce); }
bool setupOpen() { if (windowOpen && (int32_t)(millis() - windowEnds) >= 0) { windowOpen = false; nonce[0] = 0; } return windowOpen; }

bool wifiStored() { wifi_config_t c = {}; return esp_wifi_get_config(WIFI_IF_STA, &c) == ESP_OK && c.sta.ssid[0]; }

void bleBegin() {
  if (bleOn || bleGone || !*who.code) return;
  wifi_prov_mgr_config_t c = {}; c.scheme = wifi_prov_scheme_ble;
  wifi_prov_event_handler_t free = WIFI_PROV_SCHEME_BLE_EVENT_HANDLER_FREE_BTDM; c.scheme_event_handler = free;
  if (wifi_prov_mgr_init(c) != ESP_OK) return;
  static uint8_t service[16] = {0xb4,0xdf,0x5a,0x1c,0x3f,0x6b,0xf4,0xbf,0xea,0x4a,0x82,0x03,0x04,0x90,0x1a,0x02};
  wifi_prov_scheme_ble_set_service_uuid(service);
  const char* name = *who.id ? who.id : "HIVESCALE";
  // Security 1: encrypted session, and the phone must know the setup code from the label.
  bleOn = wifi_prov_mgr_start_provisioning(WIFI_PROV_SECURITY_1, who.code, name, nullptr) == ESP_OK;
  if (!bleOn) wifi_prov_mgr_deinit();
  Serial.println(bleOn ? "Bluetooth setup is open" : "Bluetooth setup could not start");
}

void openWindow() {
  windowOpen = true; windowEnds = millis() + SETUP_WINDOW_MS; windowLimit = millis() + 12 * SETUP_WINDOW_MS; newNonce();
  { Locked lock; commander.pairing = true; commander.pairingUntilMs = windowEnds; }
  Serial.println("Setup window open for ten minutes");
  if (mqttUp) sendStatus();
}

/** The two lines at the top of this file. Returns true when they are new and were handed to the Wi-Fi driver. */
bool wifiFromSketch() {
  if (!strcmp(ssid, "YOUR_WIFI_SSID") || !*ssid) return false;
  String both = String(ssid) + "\n" + password;
  uint32_t mark = crc32(both.c_str(), both.length()), applied = nvs.p.getUInt("wifiLines", 0);
  if (applied == mark && wifiStored()) return false;
  WiFi.begin(ssid, password);  // the driver stores it, as it did for the old sketch
  nvs.p.putUInt("wifiLines", mark);
  return true;
}

void wifiEvent(arduino_event_t* e) {
  switch (e->event_id) {
    case ARDUINO_EVENT_PROV_CRED_FAIL: Serial.println("Wi-Fi refused the details. Send them again."); wifi_prov_mgr_reset_sm_state_on_failure(); break;
    case ARDUINO_EVENT_PROV_END: wifi_prov_mgr_deinit(); bleOn = false; bleGone = true; break;  // radio memory is returned
    case ARDUINO_EVENT_WIFI_STA_GOT_IP: Serial.print("HiveScale http://"); Serial.println(WiFi.localIP()); break;
    default: break;
  }
}

void button() {
  static bool was = false, held = false; static uint32_t since = 0, changed = 0;
  bool down = digitalRead(SETUP_BUTTON) == LOW;
  if (down != was && millis() - changed > 40) {
    changed = millis(); was = down;
    if (down) { since = millis(); held = false; }
    else if (!held) { openWindow(); if (!wifiStored()) bleBegin(); }
  }
  if (down && was && !held && millis() - since > 5000) {  // Bluetooth memory may be gone, so start it in a fresh boot
    held = true; nvs.p.putBool("openBle", true); Serial.println("Restarting into Bluetooth setup"); delay(100); ESP.restart();
  }
  digitalWrite(LED_BUILTIN, setupOpen() ? millis() / 250 % 2 : LOW);
}

// --- local page --------------------------------------------------------------------------------------------

void sendState() {
  static char body[1800]; Text t(body, sizeof body);
  {
    Locked lock; uint32_t ms = millis(); Second s; bool whole = cal.revision != 0;
    for (int i = 0; i < 4; ++i) { s.fault[i] = cells[i].fault(ms); if (s.fault[i] != hive::OK) whole = false; s.g[i] = cal.revision ? grams(cal, i, cells[i].mean()) : 0; }
    t.f("{\"id\":\"%s\",\"fw\":\"%s\",\"rev\":%lu,\"readable\":%s,\"cfg\":[", who.id, FIRMWARE, (unsigned long)cal.revision, calibrationReadable ? "true" : "false");
    for (int i = 0; i < 4 && cal.revision; ++i) t.f("%s[%.4f,%.7f]", i ? "," : "", cal.pair[i][0], cal.pair[i][1]);  // same text as the old sketch
    t.f("],\"g\":[");
    for (int i = 0; i < 4; ++i) { if (i) t.f(","); t.num(cal.revision && s.fault[i] == hive::OK ? (int32_t)lround(s.g[i]) : NONE); }
    t.f("],\"gross\":").num(whole ? (int32_t)lround(s.gross()) : NONE).f(",\"raw\":[");
    for (int i = 0; i < 4; ++i) t.f("%s%ld", i ? "," : "", (long)cells[i].raw);
    t.f("],\"count\":["); for (int i = 0; i < 4; ++i) t.f("%s%lu", i ? "," : "", (unsigned long)cells[i].count);
    t.f("],\"age\":["); for (int i = 0; i < 4; ++i) t.f("%s%lu", i ? "," : "", (unsigned long)(ms - cells[i].seen));
    t.f("],\"faults\":["); for (int i = 0; i < 4; ++i) t.f("%s\"%s\"", i ? "," : "", faultText(s.fault[i]));
    static const char* modes[] = {"idle", "empty", "place", "remove", "review"};
    Fault f = cells[calibrator.cell & 3].fault(ms);
    t.f("],\"cal\":{\"mode\":\"%s\",\"cell\":%d,\"trials\":%d,\"mass\":%g,\"n\":%d,\"mean\":%ld,\"reason\":\"%s\",\"draft\":[", modes[calibrator.mode], calibrator.cell, calibrator.trials,
        calibrator.mass, calibrator.collected(), lround(calibrator.mean()), calibrator.busy() ? calibrator.reason(f) : "");
    for (int i = 0; i < 4; ++i) t.f("%s[%.4f,%.7f]", i ? "," : "", calibrator.draft.pair[i][0], calibrator.draft.pair[i][1]);
    t.f("]},\"tare\":{\"version\":%lu,\"mass_g\":%ld}", (unsigned long)commander.tare.version, (long)commander.tare.mass);
  }
  t.f(",\"clock\":%s,\"mqtt\":%s,\"queue\":%lu,\"window\":%lu,\"nonce\":\"%s\"}", unixNow() ? "true" : "false", mqttUp ? "true" : "false", (unsigned long)queue.pending,
      setupOpen() ? (unsigned long)((windowEnds - millis()) / 1000 + 1) : 0UL, nonce);
  server.sendHeader("Cache-Control", "no-store");
  server.send(t.ok ? 200 : 500, "application/json", body);
}

void change() {  // needs the button on the board and the code on the label. Each proof works once
  if (!setupOpen()) return server.send(409, "text/plain", "Press the setup button on the board first.");
  String action = server.arg("plain");
  if (action.length() > 40) return server.send(400, "text/plain", "Invalid request.");
  char message[96], expect[65];
  snprintf(message, sizeof message, "%s\n%s", nonce, action.c_str()); hmacHex(commander.key, message, expect);
  if (!same(expect, server.header("X-Hive-Proof").c_str())) return server.send(403, "text/plain", "The setup code does not match this scale.");
  newNonce();
  if ((int32_t)(windowLimit - millis()) > (int32_t)SETUP_WINDOW_MS) windowEnds = millis() + SETUP_WINDOW_MS;  // work extends it, two hours at most
  const char* problem = nullptr;
  {
    Locked lock; uint32_t ms = millis(); Fault f = cells[calibrator.cell & 3].fault(ms);
    if (action.startsWith("start ")) problem = commander.measuring() ? "An empty-hive measurement is running." : calibrator.start(atof(action.c_str() + 6)) ? nullptr : "Enter a positive reference in kg (minimum 0.001).";
    else if (action == "capture") problem = calibrator.capture(f) ? nullptr : "Not ready. Read the note above the button.";
    else if (action == "restart") { if (calibrator.busy()) calibrator.restartCell(); }
    else if (action == "cancel") calibrator.cancel();
    else if (action.startsWith("save ") || action == "zero") {
      Calibration next;
      if (action == "zero") problem = calibrator.mode == Calibrator::IDLE && cal.revision && platformZero(cells, cal, ms, next) ? nullptr : "Wait for stable readings from all four cells.";
      else {
        next = calibrator.draft;
        if (calibrator.mode != Calibrator::REVIEW) problem = "Finish all four cells first.";
        else if (strtoul(action.c_str() + 5, nullptr, 10) != cal.revision) problem = "Settings changed.";
      }
      if (!problem) {
        next.revision = cal.revision + 1;
        if (saveCalibration(nvs, cal, next)) { calibrator.cancel(); calibrationReadable = true; } else problem = "Storage error. The previous calibration is still in use.";
      }
    } else problem = "Unknown action.";
  }
  if (problem) server.send(409, "text/plain", problem); else server.send(200, "text/plain", "ok");
}

// --- bench provisioning over USB: one line, "HIVESCALE {json}". Secrets are never printed ---------------------

void loadIdentity() {
  nvs.get("identity", &who, sizeof who);
  if (!*who.code) {  // an upgraded baseline board: local pages still need a secret of their own
    static const char letters[] = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"; uint8_t b[16]; randomBytes(b, 16);
    for (int i = 0; i < 16; ++i) who.code[i] = letters[b[i] & 31];
    who.code[16] = 0;
    if (!nvs.put("identity", &who, sizeof who)) who.code[0] = 0;
    else Serial.printf("New setup code for this board: %s (write it on a label)\n", who.code);
  }
  pairingKey(who.code, commander.key); commander.device = who.id;
  snprintf(topicRoot, sizeof topicRoot, "hivescale/v1/devices/%s/", who.id);
}

void printCalibration() {
  if (!cal.revision) { Serial.println(calibrationReadable ? "No calibration stored yet" : "The stored calibration could not be read. It was left untouched."); return; }
  Serial.printf("Stored calibration, revision %lu\n", (unsigned long)cal.revision);
  for (int i = 0; i < 4; ++i) Serial.printf("  C%d  zero %.4f  counts per kg %.7f\n", i + 1, cal.pair[i][0], cal.pair[i][1]);
}

void serialLine() {
  static char* line = nullptr; static size_t n = 0;
  if (!line && !(line = (char*)malloc(4096))) return;
  while (Serial.available()) {
    int c = Serial.read();
    if (c != '\n') { if (n < 4095) line[n++] = (char)c; continue; }
    line[n] = 0; n = 0;
    if (!strncmp(line, "HIVESCALE calibration", 21)) { Locked lock; printCalibration(); continue; }
    if (!strncmp(line, "HIVESCALE label", 15)) {  // only a code this board made for itself, never a factory one
      Serial.println(*who.id ? "The setup code is on the factory label." : who.code); continue;
    }
    if (strncmp(line, "HIVESCALE {", 11)) continue;
    cJSON* j = cJSON_Parse(line + 10); static Identity next; next = {};
    char code[24] = ""; size_t k = 0; for (const char* p = text(j, "setup_code"); *p && k < 23; ++p) if (isalnum((unsigned char)*p)) code[k++] = toupper(*p);
    uint32_t port = number(j, "port");
    bool ok = plainId(text(j, "device_id"), sizeof next.id) && copy(next.id, text(j, "device_id")) && copy(next.password, text(j, "mqtt_password")) && *next.password && k == 16
      && copy(next.code, code) && copy(next.host, text(j, "host")) && *next.host && copy(next.ca, text(j, "ca")) && strstr(next.ca, "BEGIN CERTIFICATE") && port > 0 && port < 65536;
    next.port = (uint16_t)port; cJSON_Delete(j); memset(line, 0, 4096);
    ok = ok && nvs.put("identity", &next, sizeof next);
    Serial.println(ok ? "Identity stored. Restarting." : "Identity refused. Nothing was changed.");
    if (ok) { delay(200); ESP.restart(); }
  }
}

void begin() {
  Serial.setRxBufferSize(4096); Serial.begin(115200);
  pinMode(SETUP_BUTTON, INPUT_PULLUP); pinMode(LED_BUILTIN, OUTPUT);
  for (int i = 0; i < 4; ++i) scales[i].begin(DT_PINS[i], SCK_PINS[i]);
  guard = xSemaphoreCreateMutex(); minutes = xQueueCreate(10, sizeof(Record)); acks = xQueueCreate(4, sizeof(Ack)); inbox = xQueueCreate(16, sizeof(Message));
  randomBytes(bootId, 16); bootId[6] = (bootId[6] & 15) | 0x40; bootId[8] = (bootId[8] & 63) | 0x80; uuidText(bootId, boot);
  nvs.ok = nvs.p.begin("hive", false);
  // Never tare, zero or rewrite the calibration here. The baseline values are only read.
  calibrationReadable = loadCalibration(nvs, cal) || !nvs.p.isKey("wifiCal");
  commander.randomBytes = randomBytes; commander.begin(); loadIdentity();
  flash.part = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_FAT, "ffat");
  if (!flash.part || flash.part->size < QUEUE_SECTORS * 4096 || !queue.begin()) { flash.part = nullptr; Serial.println("No storage partition. Readings are not kept while offline."); }

  WiFi.onEvent(wifiEvent); WiFi.mode(WIFI_STA); WiFi.setAutoReconnect(true);
  bool openBle = nvs.p.getBool("openBle", false);
  if (openBle) { nvs.p.remove("openBle"); openWindow(); bleBegin(); }
  else if (bool fresh = wifiFromSketch(); fresh || wifiStored()) {
    esp_bt_mem_release(ESP_BT_MODE_BTDM); bleGone = true;
    if (!fresh) WiFi.begin();  // the stored network, also the one of the old sketch
  }
  else Serial.println("No Wi-Fi stored. Press the setup button.");
  configTime(0, 0, "pool.ntp.org", "time.google.com");

  static const char* headers[] = {"X-Hive-Proof"}; server.collectHeaders(headers, 1);
  server.on("/", HTTP_GET, [] { server.send_P(200, "text/html; charset=utf-8", PAGE); });
  server.on("/data", HTTP_GET, sendState); server.on("/do", HTTP_POST, change);
  esp_task_wdt_init(15, true);
  xTaskCreatePinnedToCore(acquire, "acquire", 8192, nullptr, 3, nullptr, 1);
}

void run() {
  static bool serving = false, shown = false; static uint32_t lastStatus = 0, offlineSince = 0;
  if (!shown && millis() > 4000) { shown = true; Locked lock; printCalibration(); }  // late enough for a serial monitor
  button(); serialLine();
  if (!setupOpen() && bleOn) wifi_prov_mgr_stop_provisioning();
  bool up = WiFi.isConnected();
  if (up && !serving) { server.begin(); serving = true; mqttBegin(); }
  if (up) { server.handleClient(); offlineSince = 0; }
  else if (!bleOn && wifiStored()) {  // bounded reconnection
    if (!offlineSince) offlineSince = millis() | 1;
    else if (millis() - offlineSince > 30000) { WiFi.reconnect(); offlineSince = millis() | 1; }
  }
  Ack a; while (xQueueReceive(acks, &a, 0) == pdTRUE) sendAck(a);  // if this one is lost, the repeated command id is answered again
  Message m;
  while (xQueueReceive(inbox, &m, 0) == pdTRUE) {
    cJSON* j = cJSON_Parse(m.body); free(m.body);
    if (j) { if (m.receipt) onReceipt(j); else onCommand(j); cJSON_Delete(j); }
  }
  if (mqttFresh || (mqttUp && millis() - lastStatus > 30000)) {
    if (mqttFresh) for (Flight& f : flights) f.at = Queue::NOWHERE;
    mqttFresh = false; lastStatus = millis(); sendStatus();
  }
  deliver();
  delay(2);
}
}  // namespace board

void setup() { board::begin(); }
void loop() { board::run(); }
