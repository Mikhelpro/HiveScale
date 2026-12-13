// Host tests of firmware/HiveScaleCloud/core.h. Run through pytest (tests/test_firmware.py).
//   core_test            run the checks
//   core_test json       print telemetry and acknowledgements for schema validation
//   core_test replay     read "raw c" samples and actions from stdin, for comparison with the baseline JavaScript
#include <map>
#include <string>
#include <vector>
#include <cstdlib>
#include "../HiveScaleCloud/core.h"
using namespace hive;

static int failures = 0;
#define CHECK(x) do { if (!(x)) { ++failures; printf("FAILED %s:%d %s\n", __FILE__, __LINE__, #x); } } while (0)

struct Memory : Store {
  std::map<std::string, std::string> data; int failAfter = -1; std::vector<std::string> writes;
  size_t get(const char* k, void* to, size_t n) override {
    auto it = data.find(k); if (it == data.end()) return 0;
    memcpy(to, it->second.data(), it->second.size() < n ? it->second.size() : n); return it->second.size();
  }
  bool put(const char* k, const void* from, size_t n) override {
    if (failAfter == 0) return false;
    if (failAfter > 0) --failAfter;
    writes.push_back(k); data[k] = std::string((const char*)from, n); return true;
  }
};

struct Chip : Flash {  // NOR behaviour, with a power cut after a chosen number of written bytes
  std::vector<uint8_t> m; int budget = -1; std::vector<int> erases;
  explicit Chip(int sectors) : m(sectors * 4096, 0xA5), erases(sectors) {}  // starts with foreign data
  bool read(uint32_t at, void* to, size_t n) override { if (at + n > m.size()) return false; memcpy(to, &m[at], n); return true; }
  bool write(uint32_t at, const void* from, size_t n) override {
    for (size_t i = 0; i < n; ++i) { if (budget == 0) return false; if (budget > 0) --budget; m[at + i] &= ((const uint8_t*)from)[i]; }
    return true;
  }
  bool erase(uint32_t s) override { if (budget == 0) return false; memset(&m[s * 4096], 0xFF, 4096); ++erases[s]; return true; }
};

static void randomBytes(uint8_t* p, size_t n) { while (n--) *p++ = (uint8_t)rand(); }

static const Calibration CAL = {3, {{10000, 12000}, {10000, -13000}, {10000, 14500}, {10000, 11200}}};

// Publishes one second of samples for a load given in kg per cell. A missing cell gets nothing.
static Second second(Cell cells[4], const Calibration& cal, uint32_t& ms, const double kg[4], int missing = -1, int saturated = -1) {
  for (int k = 0; k < 10; ++k) {
    ms += 100;
    for (int i = 0; i < 4; ++i) if (i != missing) cells[i].add(i == saturated ? SATURATION : (int32_t)lround(cal.pair[i][0] + cal.pair[i][1] * kg[i]) + (k % 3 - 1) * 5, ms);
  }
  return closeSecond(cells, cal, ms + 10);
}

static void calibration() {
  // The exact 36 bytes a baseline board has in NVS, little endian: revision then four float pairs.
  static const unsigned char original[36] = {7,0,0,0, 0x00,0x40,0x1c,0x46, 0x00,0x80,0x3b,0x46, 0,0x40,0x1c,0x46, 0,0x20,0x4b,0xc6,
                                             0,0x40,0x1c,0x46, 0,0x90,0x62,0x46, 0,0x40,0x1c,0x46, 0,0,0x2f,0x46};
  Memory nvs; nvs.data["wifiCal"] = std::string((const char*)original, 36);
  Calibration c;
  CHECK(loadCalibration(nvs, c));
  CHECK(c.revision == 7 && c.pair[0][0] == 10000 && c.pair[0][1] == 12000 && c.pair[1][1] == -13000 && c.pair[2][1] == 14500 && c.pair[3][1] == 11200);
  for (int boot = 0; boot < 5; ++boot) {  // reboots under load write nothing
    Commander cmd(nvs, c); cmd.begin(); CHECK(loadCalibration(nvs, c)); CHECK(cmd.tare.version == 0);
  }
  CHECK(nvs.writes.empty() && !memcmp(nvs.data["wifiCal"].data(), original, 36));
  // Unreadable or old-size data is never overwritten by loading.
  Memory odd; odd.data["wifiCal"] = "short"; CHECK(!loadCalibration(odd, c) && c.revision == 0 && odd.data["wifiCal"] == "short");
  // A failed write keeps the old calibration in use and in storage.
  loadCalibration(nvs, c); Calibration next = c; next.revision = 8; next.pair[0][0] = 5;
  for (int allowed = 0; allowed < 2; ++allowed) { nvs.failAfter = allowed; CHECK(!saveCalibration(nvs, c, next)); CHECK(c.revision == 7 && !memcmp(nvs.data["wifiCal"].data(), original, 36)); }
  nvs.failAfter = -1; CHECK(saveCalibration(nvs, c, next)); CHECK(c.revision == 8 && !memcmp(nvs.data["calPrev"].data(), original, 36));
  next.pair[2][1] = 0; CHECK(!saveCalibration(nvs, c, next));
}

static void guided() {  // acceptance 02 and 03
  Cell cells[4]; Calibrator cal; uint32_t ms = 1000;
  CHECK(!cal.start(0) && cal.start(2));
  const double factor[4] = {12000, -13000, 14500, 11200};
  auto feed = [&](int n, double kg) { for (int k = 0; k < n; ++k) { ms += 100; int32_t raw = (int32_t)(10000 + factor[cal.cell] * kg) + (k % 2); cells[cal.cell].add(raw, ms); cal.sample(cal.cell, raw, ms); cal.tick(cells[cal.cell].fault(ms), ms); } };
  auto fault = [&] { return cells[cal.cell].fault(ms); };
  // C4 is disconnected for the whole calibration of C1 to C3 and never blocks it.
  CHECK(cells[3].fault(ms) == NO_DATA);
  feed(9, 0); CHECK(!cal.capture(fault()) && !strcmp(cal.reason(fault()), "Collecting readings · 9/10"));
  for (int k = 0; k < 5; ++k) cal.tick(fault(), ms);  // asking again without a new sample adds nothing
  CHECK(cal.collected() == 9);
  ms += 800; cal.tick(fault(), ms); CHECK(cal.collected() == 0);  // stale clears the buffer
  CHECK(strstr(cal.reason(fault()), "Waiting for C1 · Stale"));
  for (int c = 0; c < 4; ++c) {
    feed(10, 0); CHECK(cal.capture(fault()));
    for (int k = 0; k < 10; ++k) {
      feed(10, 2); CHECK(cal.capture(fault()) && cal.mode == Calibrator::REMOVE && cal.trials == k + 1);
      feed(10, 2); CHECK(!cal.capture(fault()) && cal.trials == k + 1);  // mass still on: second placement refused
      feed(10, 0); CHECK(cal.capture(fault()));
      if (k == 4 && c == 0) { feed(10, 1.5); CHECK(!cal.capture(fault()));  feed(10, 0.001); CHECK(!cal.capture(fault())); }
    }
  }
  CHECK(cal.mode == Calibrator::REVIEW);
  for (int i = 0; i < 4; ++i) CHECK(fabs(cal.draft.pair[i][1] - factor[i]) < 1 && fabs(cal.draft.pair[i][0] - 10000) < 1);
  CHECK(cal.draft.pair[1][1] < 0);
}

static void minutes() {  // acceptance 07
  Cell cells[4]; uint32_t ms = 0; const double kg[4] = {8.2, 7.9, 8.1, 7.8};
  auto run = [&](int good, int missing, int saturated, int bad) {
    Minute m; Record r = {};
    for (int s = 0; s < good; ++s) m.add(second(cells, CAL, ms, kg), true, false);
    for (int s = 0; s < bad; ++s) m.add(second(cells, CAL, ms, kg, missing, saturated), true, false);
    CHECK(m.full()); m.close(r); return r;
  };
  Record r = run(60, -1, -1, 0);
  CHECK(r.valid == 60 && r.window == 60 && r.faults == 0 && abs(r.cell[0] + r.cell[1] + r.cell[2] + r.cell[3] - 32000) < 5 && r.range >= 0 && r.range < 5);
  r = run(0, 2, -1, 60); CHECK(r.range == NONE && r.valid == 0 && r.cell[2] == NONE && r.cell[0] == 8200 && (r.faults >> 4 & 3) == STALE);
  r = run(0, -1, 2, 60); CHECK(r.range == NONE && (r.faults >> 4 & 3) == SATURATED);
  r = run(40, 2, -1, 20); CHECK(r.valid >= 40 && r.range != NONE && r.faults == 0);  // a short dropout keeps the total
  r = run(60, -1, -1, 0); CHECK(r.valid == 60 && r.faults == 0);
  Minute m; for (int s = 0; s < 60; ++s) m.add(second(cells, Calibration{}, ms, kg), false, false);
  m.close(r); CHECK(r.cell[0] == NONE && r.raw[0] != NONE && r.faults == F_NOT_CALIBRATED);
}

static void queue() {
  Chip chip(4); Record r = {}, got; strcpy(r.installation, "install-03");
  { Queue q(chip, 4); CHECK(q.begin() && q.pending == 0);
    for (uint32_t i = 1; i <= 40; ++i) { r.seq = i; CHECK(q.push(r) != Queue::NOWHERE); }
    CHECK(q.pending == 40);
    uint32_t at = q.next(q.first(), got); CHECK(got.seq == 1);
    CHECK(q.done(at) && !q.done(at)); at = q.next(q.first(), got); CHECK(got.seq == 2);
    uint32_t third = q.next(q.after(at), got); CHECK(got.seq == 3 && q.done(third)); CHECK(q.pending == 38); }
  { Queue q(chip, 4); CHECK(q.begin() && q.pending == 38);  // restart keeps what was not receipted
    uint32_t at = q.next(q.first(), got); CHECK(got.seq == 2); at = q.next(q.after(at), got); CHECK(got.seq == 4);
    for (uint32_t i = 41; i <= 300; ++i) { r.seq = i; q.push(r); }
    CHECK(q.dropped > 0 && q.dropped + q.pending == 298);
    at = q.next(q.first(), got); uint32_t expect = 300 - q.pending + 1, n = 0;
    for (; at != Queue::NOWHERE; at = q.next(q.after(at), got)) { CHECK(got.seq == expect++); ++n; }
    CHECK(n == q.pending);
    int lo = chip.erases[0], hi = lo; for (int e : chip.erases) { lo = e < lo ? e : lo; hi = e > hi ? e : hi; } CHECK(hi - lo <= 1); }  // even wear
  for (int cut = 0; cut < 900; cut += 7) {  // power cuts at many points never lose or invent a finished record
    Chip c(3); uint32_t written = 0; Queue q(c, 3); q.begin(); c.budget = cut;
    for (uint32_t i = 1; i <= 8; ++i) { r.seq = i; if (q.push(r) == Queue::NOWHERE) break; written = i; }
    c.budget = -1; Queue again(c, 3); CHECK(again.begin() && again.pending == written);
    r.seq = 99; CHECK(again.push(r) != Queue::NOWHERE); uint32_t seen = 0;
    for (uint32_t at = again.next(again.first(), got); at != Queue::NOWHERE; at = again.next(again.after(at), got)) ++seen;
    CHECK(seen == written + 1 && got.seq == 99);
  }
}

struct Bench {  // a board with a load, driven second by second
  Memory nvs; Calibration cal = CAL; Cell cells[4]; uint32_t ms = 0, now = 1796000000; double kg[4] = {4.5, 4.5, 4.5, 4.5}; int missing = -1;
  Commander* c = nullptr; Ack ack;
  Bench() { boot(); strcpy(c->installation, "install-03"); nvs.put("install", "install-03", 11); run(12); }
  ~Bench() { delete c; }
  void boot() { delete c; c = new Commander(nvs, cal); c->device = "HS-0007"; c->randomBytes = randomBytes; pairingKey("ABCD-EFGH-JKMN-PQRS", c->key); c->begin(); }
  bool run(int seconds) { bool out = false; while (seconds--) { ++now; out |= c->second(second(cells, cal, ms, kg, missing), now, ack); } return out; }
  Command make(Command::Type t, const char* id) { Command x; x.type = t; strcpy(x.id, id); strcpy(x.installation, "install-03"); x.expires = now + 150; x.calibration = cal.revision; x.tare = c->tare.version; return x; }
  bool send(const Command& x) { return c->handle(x, now, ms, ack); }
  std::string token() { const char* p = strstr(ack.result, "preview_token\":\""); return p ? std::string(p + 16, 32) : ""; }
  bool is(const char* outcome, const char* reason) { bool ok = !strcmp(ack.outcome, outcome) && !strcmp(ack.reason, reason); if (!ok) printf("got %s %s\n", ack.outcome, ack.reason); return ok; }
};

static void tare() {  // acceptance 08 and 09
  { Bench b; Command p = b.make(Command::PREVIEW, "p1"); CHECK(!b.send(p)); CHECK(!b.run(58)); CHECK(!b.send(p)); CHECK(b.run(2) && b.is("applied", ""));
    CHECK(strstr(b.ack.result, "\"mass_g\":18000"));
    Command c = b.make(Command::CONFIRM, "c1"); strcpy(c.token, b.token().c_str());
    CHECK(b.send(c) && b.is("applied", "") && b.c->tare.version == 1 && b.c->tare.mass == 18000 && !b.ack.replayed);
    CHECK(b.send(c) && b.is("applied", "") && b.ack.replayed && b.c->tare.version == 1);  // acknowledgement lost, same id again
    b.boot(); b.run(12); CHECK(b.c->tare.version == 1 && !strcmp(b.c->tare.command, "c1"));
    CHECK(b.send(c) && b.is("applied", "") && b.ack.replayed && b.c->tare.version == 1);  // and after a restart
    Command again = c; strcpy(again.id, "c2"); again.tare = 1; CHECK(b.send(again) && b.is("rejected", "preview_unknown"));
    // Tare survives an interrupted write of the next version.
    b.send(b.make(Command::PREVIEW, "p2")); b.run(60); Command n = b.make(Command::CONFIRM, "c3"); strcpy(n.token, b.token().c_str());
    b.nvs.failAfter = 0; CHECK(b.send(n) && b.is("rejected", "storage_error")); b.nvs.failAfter = -1; b.boot(); CHECK(b.c->tare.version == 1);
    b.nvs.data["tareB"] = std::string(sizeof(Tare), '\1'); b.boot(); CHECK(b.c->tare.version == 1 && b.c->tare.mass == 18000); }
  auto refused = [](const char* why, void (*change)(Bench&, Command&)) {
    Bench b; b.send(b.make(Command::PREVIEW, "p")); b.run(60); Command c = b.make(Command::CONFIRM, "c"); strcpy(c.token, b.token().c_str());
    change(b, c); CHECK(b.send(c)); CHECK(b.is(strcmp(why, "expired") ? "rejected" : "expired", why)); CHECK(b.c->tare.version == 0);
  };
  refused("mass_changed", [](Bench& b, Command&) { b.kg[0] += 0.5; b.run(12); });
  refused("preview_expired", [](Bench& b, Command& c) { b.run(181); c.expires = b.now + 60; });
  refused("expired", [](Bench& b, Command& c) { c.expires = b.now; });
  refused("support_missing", [](Bench& b, Command&) { b.missing = 3; b.run(3); });
  refused("calibration_changed", [](Bench& b, Command&) { b.cal.revision = 4; });
  refused("tare_changed", [](Bench&, Command& c) { c.tare = 5; });
  refused("installation_mismatch", [](Bench&, Command& c) { strcpy(c.installation, "other"); });
  refused("preview_unknown", [](Bench&, Command& c) { c.token[0] ^= 1; });
  refused("preview_unknown", [](Bench& b, Command&) { b.boot(); b.run(12); });
  refused("clock_not_synchronised", [](Bench& b, Command&) { b.now = 0; });
  { Bench b; b.missing = 2; b.run(3); CHECK(b.send(b.make(Command::PREVIEW, "p")) && b.is("rejected", "support_missing")); }
  { Bench b; b.send(b.make(Command::PREVIEW, "p")); b.run(20); b.missing = 1; CHECK(b.run(10) && b.is("rejected", "support_missing")); }
  { Bench b; b.send(b.make(Command::PREVIEW, "p")); bool done = false; for (int i = 0; i < 60 && !done; ++i) { b.kg[0] = 4.5 + (i % 2) * .4; done = b.run(2); } CHECK(done && b.is("rejected", "unstable")); }
  { Bench b; Command m = b.make(Command::INSTALL, "i"); strcpy(m.target, "inst_new"); CHECK(b.send(m) && b.is("applied", "")); b.boot(); CHECK(!strcmp(b.c->installation, "inst_new")); }
}

static void claim() {
  Bench b; Command c = b.make(Command::CLAIM, "k1"); strcpy(c.token, "00112233445566778899aabbccddeeff");
  CHECK(b.send(c) && b.is("rejected", "pairing_closed"));
  strcpy(c.id, "k2"); b.c->pairing = true; b.c->pairingUntilMs = b.ms + 600000; CHECK(b.send(c) && b.is("applied", ""));
  strcpy(c.id, "k3"); CHECK(b.send(c) && b.is("rejected", "pairing_closed"));  // one answer per press
  b.c->pairing = true; b.c->pairingUntilMs = b.ms; CHECK(!b.c->pairingOpen(b.ms));
}

static void text() {
  CHECK(parseIso("2026-12-12T03:00:00Z") == 1797044400 && parseIso("2026-12-12T03:00:00.123Z") == 1797044400);
  CHECK(!parseIso("2026-12-12 03:00:00Z") && !parseIso("") && !parseIso("2026-12-12T03:00:00+03:00"));
  char b[32]; Text t(b, 32); iso(t, 1797044400); CHECK(!strcmp(b, "\"2026-12-12T03:00:00Z\""));
  char h[65]; hmacHex("key", "The quick brown fox jumps over the lazy dog", h); CHECK(!strcmp(h, "f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8"));
  CHECK(!plainId("a\"b", 44) && plainId("install-03", 44) && !plainId("", 44));
  char small[8]; Text s(small, 8); s.f("%s", "much too long"); CHECK(!s.ok);
}

static void json() {
  Record r = {}; for (int i = 0; i < 16; ++i) r.boot[i] = (uint8_t)(i * 17);
  strcpy(r.installation, "install-03"); r.seq = 145; r.observed = 1797044400; r.uptime = 8720; r.window = 60; r.valid = 59; r.range = 24; r.calibration = 3; r.tare = 1; r.rssi = -69;
  const int32_t g[4] = {8200, 7900, 8100, 7800}; for (int i = 0; i < 4; ++i) { r.cell[i] = g[i]; r.raw[i] = 100 * i; }
  char out[1024]; telemetryJson(r, "HS-0007", "cloud-1", out, sizeof out); puts(out);
  r.observed = 0; r.range = r.cell[3] = r.raw[3] = NONE; r.installation[0] = 0; r.valid = 0; r.rssi = 0; r.faults = NO_DATA << 6 | F_CALIBRATING; telemetryJson(r, "HS-0007", "cloud-1", out, sizeof out); puts(out);
  Bench b; char boot[37]; uuidText(r.boot, boot);
  auto say = [&] { ackJson(b.ack, "HS-0007", boot, out, sizeof out); puts(out); };
  const char* id = "65c91f2f-3895-4994-bca6-7056ba55221c";
  b.send(b.make(Command::PREVIEW, id)); b.run(60); say(); Command c = b.make(Command::CONFIRM, "75c91f2f-3895-4994-bca6-7056ba55221c"); strcpy(c.token, b.token().c_str()); b.send(c); say();
  c = b.make(Command::CLAIM, "85c91f2f-3895-4994-bca6-7056ba55221c"); strcpy(c.token, "00112233445566778899aabbccddeeff"); b.c->pairing = true; b.c->pairingUntilMs = b.ms + 1000; b.send(c); say();
  c = b.make(Command::PREVIEW, "95c91f2f-3895-4994-bca6-7056ba55221c"); c.expires = 1; b.send(c); say();
}

static void replay() {  // one line per step: "s <raw>" sample, "c" capture. Prints state after each capture
  Calibrator c; Cell cell; uint32_t ms = 0; char op; long raw;
  c.start(2);
  while (scanf(" %c", &op) == 1) {
    if (op == 's') { if (scanf("%ld", &raw) != 1) break; ms += 100; cell.add(raw, ms); c.sample(c.cell, raw, ms); }
    else { bool ok = c.capture(OK); static const char* n[] = {"home", "empty", "place", "remove", "review"}; printf("%d %s %d %d\n", ok, n[c.mode], c.cell, c.trials); }
  }
  if (c.mode == Calibrator::REVIEW) for (auto& p : c.draft.pair) printf("%.3f %.3f\n", p[0], p[1]);
}

#ifdef OLD_SKETCH
namespace old {
#define PROGMEM
#include OLD_SKETCH
}
static void upgrade() {  // values saved by the old sketch's struct, judged by its own validity rule, read by the new code
  for (int k = 0; k < 20000; ++k) {
    old::Calibration a = {}; a.revision = rand() % 50;
    for (auto& p : a.pair) { p[0] = (rand() - RAND_MAX / 2) * 400.f; p[1] = (rand() - RAND_MAX / 2) * 3.7f; }
    if (k % 7 == 0) a.pair[k % 4][1] = 0;
    if (k % 11 == 0) a.pair[k % 4][0] = NAN;
    if (k % 13 == 0) a.pair[k % 4][1] = INFINITY;
    Memory nvs; nvs.put("wifiCal", &a, sizeof a); nvs.writes.clear();
    Calibration b; bool ok = loadCalibration(nvs, b);
    CHECK(ok == old::validCalibration(a) && nvs.writes.empty());
    if (ok) for (int i = 0; i < 4; ++i) {
      CHECK(b.revision == a.revision && b.pair[i][0] == a.pair[i][0] && b.pair[i][1] == a.pair[i][1]);
      double raw = a.pair[i][0] + a.pair[i][1] * 8.25;  // the old page: (x - zero) / factor
      CHECK(fabs(grams(b, i, raw) - 1000 * (raw - a.pair[i][0]) / a.pair[i][1]) < 1e-3);
    }
  }
}
#else
static void upgrade() {}
#endif

int main(int argc, char** argv) {
  if (argc > 1 && !strcmp(argv[1], "json")) { json(); return 0; }
  if (argc > 1 && !strcmp(argv[1], "replay")) { replay(); return 0; }
  upgrade(); text(); calibration(); guided(); minutes(); queue(); tare(); claim();
  printf(failures ? "%d FAILED\n" : "PASS\n", failures);
  return failures != 0;
}
