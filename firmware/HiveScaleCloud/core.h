// HiveScale instrument logic. Plain C++ without Arduino, network or hardware, so firmware/tests runs the
// same code on a computer. Cell order everywhere: left rear, left front, right rear, right front.
#pragma once
#include <math.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

namespace hive {

constexpr int CELLS = 4;
constexpr int32_t NONE = INT32_MIN;  // an unknown value, sent as null and never as zero
constexpr uint32_t STALE_MS = 750, GAP_MS = 1500;
constexpr int32_t SATURATION = 8388607;

// --- text ---------------------------------------------------------------------------------------------

struct Text {  // bounded formatter. `ok` turns false instead of writing past the end
  char* p; size_t cap; size_t n = 0; bool ok = true;
  Text(char* buffer, size_t size) : p(buffer), cap(size) { p[0] = 0; }
  Text& f(const char* format, ...) __attribute__((format(printf, 2, 3))) {
    va_list args; va_start(args, format);
    int k = vsnprintf(p + n, cap - n, format, args);
    va_end(args);
    if (k < 0 || n + k >= cap) ok = false; else n += k;
    return *this;
  }
  Text& num(int32_t v) { return v == NONE ? f("null") : f("%ld", (long)v); }
  Text& str(const char* s) { return s && *s ? f("\"%s\"", s) : f("null"); }
};

inline bool plainId(const char* s, size_t limit) {  // ids are copied into JSON, so nothing else is accepted
  size_t n = s ? strlen(s) : 0;
  if (!n || n >= limit) return false;
  for (; *s; ++s) if (!((*s >= '0' && *s <= '9') || (*s >= 'a' && *s <= 'z') || (*s >= 'A' && *s <= 'Z') || *s == '-' || *s == '_')) return false;
  return true;
}

inline int64_t daysFromCivil(int y, int m, int d) {
  y -= m <= 2;
  int era = y / 400, yoe = y - era * 400, doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
  return (int64_t)era * 146097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719468;
}

inline uint32_t parseIso(const char* s) {  // "2026-12-12T03:00:00Z". 0 when malformed
  int y, mo, d, h, mi, se, n = 0;
  if (!s || sscanf(s, "%4d-%2d-%2dT%2d:%2d:%2d%n", &y, &mo, &d, &h, &mi, &se, &n) != 6 || n != 19 || s[strlen(s) - 1] != 'Z') return 0;
  if (y < 2025 || y > 2100 || mo < 1 || mo > 12 || d < 1 || d > 31 || h > 23 || mi > 59 || se > 60) return 0;
  return (uint32_t)(daysFromCivil(y, mo, d) * 86400 + h * 3600 + mi * 60 + se);
}

inline void iso(Text& t, uint32_t at) {  // a quoted UTC time, or null when the clock was unknown
  if (!at) { t.f("null"); return; }
  int64_t z = at / 86400 + 719468;
  int era = (int)(z / 146097), doe = (int)(z - (int64_t)era * 146097);
  int yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365, doy = doe - (365 * yoe + yoe / 4 - yoe / 100), mp = (5 * doy + 2) / 153;
  int d = doy - (153 * mp + 2) / 5 + 1, m = mp < 10 ? mp + 3 : mp - 9, y = yoe + era * 400 + (m <= 2);
  uint32_t s = at % 86400;
  t.f("\"%04d-%02d-%02dT%02u:%02u:%02uZ\"", y, m, d, (unsigned)(s / 3600), (unsigned)(s / 60 % 60), (unsigned)(s % 60));
}

inline void uuidText(const uint8_t b[16], char out[37]) {
  Text t(out, 37);
  for (int i = 0; i < 16; ++i) t.f(i == 4 || i == 6 || i == 8 || i == 10 ? "-%02x" : "%02x", b[i]);
}

inline uint32_t crc32(const void* data, size_t n) {
  uint32_t c = ~0u;
  for (const uint8_t* p = (const uint8_t*)data; n--; ++p) { c ^= *p; for (int k = 0; k < 8; ++k) c = c >> 1 ^ (c & 1 ? 0xEDB88320u : 0); }
  return ~c;
}

// --- SHA-256 and HMAC, for the claim proof and local write authorisation ---------------------------------

struct Sha256 {
  uint32_t h[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
  uint8_t block[64]; size_t fill = 0; uint64_t total = 0;
  static uint32_t r(uint32_t x, int n) { return x >> n | x << (32 - n); }
  void round() {
    static const uint32_t K[64] = {
      0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,
      0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,
      0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,
      0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,
      0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
    uint32_t w[64], s[8];
    for (int i = 0; i < 16; ++i) w[i] = (uint32_t)block[4*i] << 24 | (uint32_t)block[4*i+1] << 16 | (uint32_t)block[4*i+2] << 8 | block[4*i+3];
    for (int i = 16; i < 64; ++i) w[i] = w[i-16] + (r(w[i-15],7) ^ r(w[i-15],18) ^ w[i-15] >> 3) + w[i-7] + (r(w[i-2],17) ^ r(w[i-2],19) ^ w[i-2] >> 10);
    memcpy(s, h, sizeof s);
    for (int i = 0; i < 64; ++i) {
      uint32_t a = s[7] + (r(s[4],6) ^ r(s[4],11) ^ r(s[4],25)) + ((s[4] & s[5]) ^ (~s[4] & s[6])) + K[i] + w[i];
      uint32_t b = (r(s[0],2) ^ r(s[0],13) ^ r(s[0],22)) + ((s[0] & s[1]) ^ (s[0] & s[2]) ^ (s[1] & s[2]));
      memmove(s + 1, s, 7 * sizeof *s); s[4] += a; s[0] = a + b;
    }
    for (int i = 0; i < 8; ++i) h[i] += s[i];
  }
  void add(const void* data, size_t n) {
    total += n;
    for (const uint8_t* p = (const uint8_t*)data; n--;) { block[fill++] = *p++; if (fill == 64) { round(); fill = 0; } }
  }
  void finish(uint8_t out[32]) {
    uint64_t bits = total * 8; uint8_t one = 0x80, zero = 0, len[8];
    for (int i = 0; i < 8; ++i) len[i] = (uint8_t)(bits >> (56 - 8 * i));
    add(&one, 1);
    while (fill != 56) add(&zero, 1);
    add(len, 8);
    for (int i = 0; i < 32; ++i) out[i] = (uint8_t)(h[i / 4] >> (24 - 8 * (i % 4)));
  }
};

inline void hex(const uint8_t* b, size_t n, char* out) { for (size_t i = 0; i < n; ++i) snprintf(out + 2 * i, 3, "%02x", b[i]); }

inline void sha256Hex(const char* text, char out[65]) {
  Sha256 s; uint8_t d[32]; s.add(text, strlen(text)); s.finish(d); hex(d, 32, out);
}

inline void hmacHex(const char* key, const char* message, char out[65]) {
  uint8_t pad[64] = {}, d[32]; size_t n = strlen(key);
  if (n > 64) { Sha256 k; k.add(key, n); k.finish(pad); } else memcpy(pad, key, n);
  for (uint8_t& b : pad) b ^= 0x36;
  Sha256 in; in.add(pad, 64); in.add(message, strlen(message)); in.finish(d);
  for (uint8_t& b : pad) b ^= 0x36 ^ 0x5c;
  Sha256 o; o.add(pad, 64); o.add(d, 32); o.finish(d); hex(d, 32, out);
}

inline bool same(const char* a, const char* b) {  // constant time for equal lengths
  size_t n = strlen(a); uint8_t diff = 0;
  if (!n || n != strlen(b)) return false;
  for (size_t i = 0; i < n; ++i) diff |= (uint8_t)(a[i] ^ b[i]);
  return !diff;
}

inline void pairingKey(const char* setupCode, char out[65]) {  // same derivation as hivescale.security.pairing_key
  char text[64]; Text t(text, sizeof text); t.f("hivescale-pair-v1|");
  for (; *setupCode; ++setupCode) {
    char c = *setupCode;
    if (c >= 'a' && c <= 'z') c -= 32;
    if ((c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z')) t.f("%c", c);
  }
  sha256Hex(text, out);
}

// --- calibration -------------------------------------------------------------------------------------------

struct Calibration {  // exactly the bytes stored by the baseline under hive/wifiCal. Do not change.
  uint32_t revision;
  float pair[CELLS][2];  // unloaded counts, signed counts per kg
};
static_assert(sizeof(Calibration) == 36, "the stored calibration layout is fixed");

inline bool valid(const Calibration& c) {
  for (const auto& p : c.pair) if (!isfinite(p[0]) || fabsf(p[0]) >= SATURATION || !isfinite(p[1]) || p[1] == 0) return false;
  return c.revision != 0;
}

inline double grams(const Calibration& c, int cell, double raw) { return (raw - c.pair[cell][0]) / c.pair[cell][1] * 1000.0; }

enum Fault : uint8_t { OK, NO_DATA, STALE, SATURATED };
inline const char* faultText(Fault f) { static const char* t[] = {"", "No data", "Stale", "Saturated"}; return t[f]; }
inline const char* faultCode(Fault f) { static const char* t[] = {"", "NO_DATA", "STALE", "SATURATED"}; return t[f]; }

struct Cell {  // one HX711 channel
  int32_t raw = 0; uint32_t seen = 0, count = 0;
  int32_t recent[10] = {}; uint8_t n = 0, at = 0;
  double sum = 0; uint16_t k = 0;  // since the last one-second tick

  void add(int32_t value, uint32_t ms) {
    if (count && ms - seen > GAP_MS) n = at = 0;
    raw = value; seen = ms; ++count;
    recent[at] = value; at = (at + 1) % 10; if (n < 10) ++n;
    sum += value; ++k;
  }
  Fault fault(uint32_t ms) const {
    return !count ? NO_DATA : ms - seen > STALE_MS ? STALE : raw >= SATURATION || raw <= -SATURATION ? SATURATED : OK;
  }
  int32_t spread() const {
    if (!n) return NONE;
    int32_t lo = recent[0], hi = lo;
    for (int i = 1; i < n; ++i) { if (recent[i] < lo) lo = recent[i]; if (recent[i] > hi) hi = recent[i]; }
    return hi - lo;
  }
  double mean() const { double s = 0; for (int i = 0; i < n; ++i) s += recent[i]; return n ? s / n : 0; }
};

/** The baseline's guided calibration, moved from the browser to the board with the same limits and messages.
    Only the active cell matters, and only distinct new samples count. */
class Calibrator {
 public:
  enum Mode : uint8_t { IDLE, EMPTY, PLACE, REMOVE, REVIEW };
  Mode mode = IDLE; int cell = 0, trials = 0; double mass = 0;
  Calibration draft = {};

  bool start(double kg) {
    if (!(kg >= 0.001 && kg <= 100000)) return false;
    mass = kg; draft = Calibration{}; cell = 0; restartCell(); return true;
  }
  void restartCell() { trials = 0; zeroSum = factorSum = first = 0; enter(EMPTY); }
  void cancel() { enter(IDLE); }
  bool busy() const { return mode == EMPTY || mode == PLACE || mode == REMOVE; }

  void sample(int c, int32_t raw, uint32_t ms) {
    if (!busy() || c != cell) return;
    if (n && ms - last > GAP_MS) n = 0;
    last = ms;
    if (raw >= SATURATION || raw <= -SATURATION) { n = 0; return; }
    if (n == 10) { memmove(buf, buf + 1, 9 * sizeof *buf); n = 9; }
    buf[n++] = raw;
  }
  void tick(Fault fault, uint32_t ms) { if (fault != OK || ms - last > GAP_MS) n = 0; }

  /** Empty when the next capture is allowed. */
  const char* reason(Fault fault) {
    if (!n) { snprintf(text, sizeof text, "Waiting for C%d · %s", cell + 1, fault == OK ? "Waiting for a new sample" : faultText(fault)); return text; }
    if (n < 10) { snprintf(text, sizeof text, "Collecting readings · %d/10", n); return text; }
    double ref = first * mass, delta = mean() - base;
    if (spread() > fmax(500, fabs(ref) * .02)) return "10/10 · Reading moving. Let it settle.";
    if (mode == PLACE && (fabs(delta) < fmax(30, spread() * 5) || (ref != 0 && fabs(delta / ref - 1) > .1))) {
      snprintf(text, sizeof text, "10/10 · Check the reference weight and placement on C%d.", cell + 1); return text;
    }
    if (mode == REMOVE && fabs(delta) > fabs(ref) * .05) return "10/10 · Waiting for the unloaded reading to return.";
    return "";
  }

  bool capture(Fault fault) {
    if (!busy() || *reason(fault)) return false;
    double x = mean();
    if (mode == PLACE) {
      double f = (x - base) / mass;
      if (!trials) first = f;
      zeroSum += base; factorSum += f; ++trials;
      enter(REMOVE);
    } else if (trials == 10) {  // ten placements and ten verified removals
      draft.pair[cell][0] = (float)(zeroSum / 10); draft.pair[cell][1] = (float)(factorSum / 10);
      if (++cell == CELLS) enter(REVIEW); else restartCell();
    } else {
      base = x; enter(PLACE);
    }
    return true;
  }
  double mean() const { double s = 0; for (int i = 0; i < n; ++i) s += buf[i]; return n ? s / n : 0; }
  int collected() const { return n; }

 private:
  int32_t buf[10] = {}; int n = 0; uint32_t last = 0;
  double base = 0, zeroSum = 0, factorSum = 0, first = 0;
  char text[96];
  void enter(Mode m) { mode = m; n = 0; }
  double spread() const {
    int32_t lo = buf[0], hi = lo;
    for (int i = 1; i < n; ++i) { if (buf[i] < lo) lo = buf[i]; if (buf[i] > hi) hi = buf[i]; }
    return (double)hi - lo;
  }
};

/** New platform zero with unchanged factors. False when the platform is not quiet. */
inline bool platformZero(const Cell cells[CELLS], const Calibration& old, uint32_t ms, Calibration& next) {
  next = old;
  for (int i = 0; i < CELLS; ++i) {
    if (cells[i].fault(ms) != OK || cells[i].n < 10 || cells[i].spread() > fabsf(old.pair[i][1]) * .05f) return false;
    next.pair[i][0] = (float)cells[i].mean();
  }
  return true;
}

// --- one-second and one-minute values --------------------------------------------------------------------

struct Second {
  double g[CELLS], raw[CELLS]; Fault fault[CELLS]; bool whole = false;
  double gross() const { return g[0] + g[1] + g[2] + g[3]; }
};

inline Second closeSecond(Cell cells[CELLS], const Calibration& cal, uint32_t ms) {
  Second s; s.whole = cal.revision != 0;
  for (int i = 0; i < CELLS; ++i) {
    Cell& c = cells[i];
    s.fault[i] = c.fault(ms);
    if (s.fault[i] == OK && !c.k) s.fault[i] = STALE;
    s.raw[i] = c.k ? c.sum / c.k : 0;
    s.g[i] = cal.revision ? grams(cal, i, s.raw[i]) : 0;
    if (s.fault[i] != OK) s.whole = false;
    c.sum = 0; c.k = 0;
  }
  return s;
}

constexpr int RECORD_INSTALLATION = 44;

enum : uint16_t { F_NOT_CALIBRATED = 1 << 8, F_CALIBRATING = 1 << 9, F_LOW_QUALITY = 1 << 10 };

struct Record {  // one minute, 128 bytes in flash
  uint8_t pending, version; uint16_t faults;  // two fault bits per cell, then the F_ flags
  uint8_t boot[16];
  uint32_t seq, observed, uptime;             // observed is 0 when the clock was unknown
  int32_t cell[CELLS], raw[CELLS], range;
  uint32_t calibration, tare;
  uint8_t window, valid; int8_t rssi; uint8_t spare;
  char installation[RECORD_INSTALLATION];
  uint32_t crc;
};
static_assert(sizeof(Record) == 128, "flash records are 128 bytes");

class Minute {
 public:
  void add(const Second& s, bool calibrated, bool calibrating) {
    ++seconds;
    if (!calibrated) flags |= F_NOT_CALIBRATED;
    if (calibrating) flags |= F_CALIBRATING;
    for (int i = 0; i < CELLS; ++i) {
      if (s.fault[i] != OK) { worst[i] = s.fault[i]; continue; }
      ++each[i]; g[i] += s.g[i]; raw[i] += s.raw[i];
      if (s.whole) { wg[i] += s.g[i]; wraw[i] += s.raw[i]; }
    }
    if (!s.whole) return;
    double t = s.gross();
    if (!whole++) lo = hi = t;
    if (t < lo) lo = t;
    if (t > hi) hi = t;
  }
  bool full() const { return seconds >= 60; }

  /** A total exists only when all four supports were valid together for at least half the minute. */
  void close(Record& r) {
    bool usable = !(flags & (F_NOT_CALIBRATED | F_CALIBRATING)), total = usable && whole >= 30;
    r.faults = flags; r.window = seconds; r.valid = total ? whole : 0;
    for (int i = 0; i < CELLS; ++i) {
      bool some = each[i] >= 30;
      r.raw[i] = total ? (int32_t)lround(wraw[i] / whole) : some ? (int32_t)lround(raw[i] / each[i]) : NONE;
      r.cell[i] = total ? (int32_t)lround(wg[i] / whole) : some && usable ? (int32_t)lround(g[i] / each[i]) : NONE;
      if (!some) r.faults |= worst[i] << (2 * i);
    }
    bool all = r.cell[0] != NONE && r.cell[1] != NONE && r.cell[2] != NONE && r.cell[3] != NONE;
    if (!total && all) { r.faults |= F_LOW_QUALITY; r.cell[0] = r.cell[1] = r.cell[2] = r.cell[3] = NONE; }
    r.range = total ? (int32_t)lround(hi - lo) : NONE;
    *this = Minute();
  }

 private:
  uint8_t seconds = 0, whole = 0, each[CELLS] = {}; uint16_t flags = 0; Fault worst[CELLS] = {NO_DATA, NO_DATA, NO_DATA, NO_DATA};
  double g[CELLS] = {}, raw[CELLS] = {}, wg[CELLS] = {}, wraw[CELLS] = {}, lo = 0, hi = 0;
};

inline bool telemetryJson(const Record& r, const char* device, const char* firmware, char* out, size_t size) {
  char boot[37]; uuidText(r.boot, boot);
  Text t(out, size);
  t.f("{\"schema\":1,\"device_id\":\"%s\",\"installation_id\":", device).str(r.installation);
  t.f(",\"boot_id\":\"%s\",\"seq\":%lu,\"observed_at\":", boot, (unsigned long)r.seq);
  iso(t, r.observed);
  t.f(",\"uptime_s\":%lu,\"clock_synced\":%s,\"window_s\":%u,\"valid_seconds\":%u,\"cell_g\":[", (unsigned long)r.uptime,
      r.observed ? "true" : "false", r.window, r.valid);
  bool whole = r.range != NONE; int32_t gross = 0;
  for (int i = 0; i < CELLS; ++i) { if (i) t.f(","); t.num(r.cell[i]); gross += whole ? r.cell[i] : 0; }
  t.f("],\"gross_g\":").num(whole ? gross : NONE).f(",\"range_g\":").num(r.range).f(",\"raw\":[");
  for (int i = 0; i < CELLS; ++i) { if (i) t.f(","); t.num(r.raw[i]); }
  t.f("],\"calibration_version\":%lu,\"tare_version\":%lu,\"faults\":[", (unsigned long)r.calibration, (unsigned long)r.tare);
  const char* sep = "";
  for (int i = 0; i < CELLS; ++i) if (Fault f = (Fault)(r.faults >> (2 * i) & 3)) { t.f("%s\"C%d_%s\"", sep, i + 1, faultCode(f)); sep = ","; }
  static const struct { uint16_t bit; const char* name; } names[] = {{F_NOT_CALIBRATED, "NOT_CALIBRATED"}, {F_CALIBRATING, "CALIBRATING"}, {F_LOW_QUALITY, "LOW_QUALITY"}};
  for (auto& x : names) if (r.faults & x.bit) { t.f("%s\"%s\"", sep, x.name); sep = ","; }
  t.f("],\"rssi_dbm\":").num(r.rssi ? r.rssi : NONE).f(",\"firmware\":\"%s\"}", firmware);
  return t.ok;
}

// --- bounded flash queue -----------------------------------------------------------------------------------

struct Flash {  // NOR flash: erase sets bits, write only clears them
  virtual bool read(uint32_t at, void* to, size_t n) = 0;
  virtual bool write(uint32_t at, const void* from, size_t n) = 0;
  virtual bool erase(uint32_t sector) = 0;
  virtual ~Flash() {}
};

/** Append-only ring of one-minute records. Every sector is erased once per full turn, which spreads wear.
    A record is dropped only after the cloud's receipt, or when the ring is full (counted in `dropped`). */
class Queue {
 public:
  static constexpr uint32_t SECTOR = 4096, SLOTS = SECTOR / sizeof(Record), MAGIC = 0x31534948;
  uint32_t pending = 0, dropped = 0;

  Queue(Flash& flash, uint32_t sectors) : io(flash), sectors(sectors) {}

  bool begin() {
    ready = false; pending = dropped = serial = 0; head = 0; slot = SLOTS;  // an empty ring starts by opening sector 0
    bool any = false;
    for (uint32_t s = 0; s < sectors; ++s) {
      Header h;
      if (!header(s, h)) continue;
      if (!any || (int32_t)(h.serial - serial) > 0) { serial = h.serial; head = s; }
      any = true;
    }
    if (!any) { head = sectors - 1; return ready = true; }
    for (slot = SLOTS; slot > 1 && blank(address(head, slot - 1)); --slot) {}
    uint32_t oldest = NOWHERE;
    for (uint32_t k = 1; k <= sectors; ++k) {
      uint32_t s = (head + k) % sectors; Header h; Record r;
      if (!header(s, h)) continue;
      for (uint32_t i = 1; i < SLOTS; ++i) if (load(address(s, i), r)) { ++pending; if (oldest == NOWHERE) oldest = address(s, i); }
    }
    tail = oldest == NOWHERE ? address(head, slot - 1) : oldest;
    return ready = true;
  }

  /** Returns the flash address, or NOWHERE when storage failed. */
  uint32_t push(Record r) {
    if (!ready || (slot >= SLOTS && !open())) return NOWHERE;
    r.pending = 0xFF; r.version = 1; r.crc = crc(r);
    uint32_t at = address(head, slot++);
    if (!io.write(at, &r, sizeof r)) return NOWHERE;
    if (!pending) tail = at;
    ++pending;
    return at;
  }

  /** The next undelivered record at or after `at`, oldest first. NOWHERE at the end. */
  uint32_t next(uint32_t at, Record& r) {
    if (!ready || !pending) return NOWHERE;
    for (uint32_t n = 0; n < sectors * SLOTS; ++n) {
      if (at / SECTOR == head && at % SECTOR / sizeof(Record) >= slot) return NOWHERE;
      if (at % SECTOR && load(at, r)) return at;
      at = after(at);
    }
    return NOWHERE;
  }
  uint32_t after(uint32_t at) const { return (at + sizeof(Record)) % (sectors * SECTOR); }
  uint32_t first() const { return tail; }

  bool done(uint32_t at) {  // clears one byte in place, no erase needed
    Record r; uint8_t zero = 0;
    if (!load(at, r) || !io.write(at, &zero, 1)) return false;
    --pending;
    if (at == tail && pending) { uint32_t n = next(after(at), r); if (n != NOWHERE) tail = n; }
    return true;
  }
  static constexpr uint32_t NOWHERE = ~0u;

 private:
  struct Header { uint32_t magic, serial, check; };
  Flash& io; uint32_t sectors, serial = 0, head = 0, slot = SLOTS, tail = 0; bool ready = false;

  static uint32_t address(uint32_t sector, uint32_t i) { return sector * SECTOR + i * sizeof(Record); }
  static uint32_t crc(const Record& r) { return crc32(&r.version, offsetof(Record, crc) - 1); }
  bool header(uint32_t s, Header& h) { return io.read(s * SECTOR, &h, sizeof h) && h.magic == MAGIC && h.check == ~h.serial; }
  bool load(uint32_t at, Record& r) { return io.read(at, &r, sizeof r) && r.pending == 0xFF && r.version == 1 && r.crc == crc(r); }
  bool blank(uint32_t at) {
    uint8_t b[sizeof(Record)];
    if (!io.read(at, b, sizeof b)) return false;
    for (uint8_t x : b) if (x != 0xFF) return false;
    return true;
  }
  bool open() {  // erase the next sector. Unsent records in it are the oldest ones and are lost
    uint32_t s = (head + 1) % sectors, lost = 0; Header h; Record r;
    if (header(s, h)) for (uint32_t i = 1; i < SLOTS; ++i) lost += load(address(s, i), r);
    bool hadTail = tail / SECTOR == s;
    if (!io.erase(s)) return false;
    pending -= lost; dropped += lost;
    h = {MAGIC, serial + 1, ~(serial + 1)};
    if (!io.write(s * SECTOR, &h, sizeof h)) return false;
    head = s; slot = 1; ++serial;
    if (hadTail && pending) { uint32_t n = next(address((s + 1) % sectors, 0), r); if (n != NOWHERE) tail = n; }
    return true;
  }
};

// --- persistent settings -----------------------------------------------------------------------------------

struct Store {  // the Preferences namespace `hive`
  virtual size_t get(const char* key, void* to, size_t size) = 0;  // bytes stored, 0 when absent
  virtual bool put(const char* key, const void* from, size_t size) = 0;
  virtual ~Store() {}
};

/** Reads the baseline layout. It never writes: an unreadable value is reported and left untouched. */
inline bool loadCalibration(Store& store, Calibration& cal) {
  Calibration c = {};
  bool ok = store.get("wifiCal", &c, sizeof c) == sizeof c && valid(c);
  cal = ok ? c : Calibration{};
  return ok;
}

/** Keeps the previous calibration under calPrev before replacing wifiCal, then reads the new one back. */
inline bool saveCalibration(Store& store, Calibration& cal, const Calibration& next) {
  if (!valid(next)) return false;
  if (cal.revision && !store.put("calPrev", &cal, sizeof cal)) return false;
  Calibration check;
  if (!store.put("wifiCal", &next, sizeof next) || !loadCalibration(store, check) || memcmp(&check, &next, sizeof next)) return false;
  cal = next;
  return true;
}

struct Tare {  // empty-hive mass, separate from the platform zero
  uint32_t format, version; int32_t mass; uint32_t applied, calibration;
  char command[37], installation[RECORD_INSTALLATION]; uint32_t check;
};

/** Two slots. The new version goes into the older slot, so a cut during the write leaves the last one intact. */
inline bool tareOk(const Tare& t) { return t.format == 1 && t.version && t.check == crc32(&t, offsetof(Tare, check)); }

inline void loadTare(Store& store, Tare& out) {
  memset(&out, 0, sizeof out);
  for (const char* key : {"tareA", "tareB"}) { Tare t; if (store.get(key, &t, sizeof t) == sizeof t && tareOk(t) && t.version > out.version) out = t; }
}

inline bool saveTare(Store& store, Tare t) {
  t.format = 1; t.check = crc32(&t, offsetof(Tare, check));
  return store.put(t.version % 2 ? "tareA" : "tareB", &t, sizeof t);
}

// --- commands ------------------------------------------------------------------------------------------------

struct Command {
  enum Type : uint8_t { UNKNOWN, PREVIEW, CONFIRM, INSTALL, CLAIM } type = UNKNOWN;
  char id[37] = "", installation[RECORD_INSTALLATION] = "", target[RECORD_INSTALLATION] = "";  // target: set_installation
  char token[65] = "";  // preview token or claim nonce
  uint32_t expires = 0, calibration = 0, tare = 0;
  static const char* name(Type t) { static const char* n[] = {"unknown", "tare_preview", "tare_confirm", "set_installation", "claim_challenge"}; return n[t]; }
};

struct Ack { char id[37] = ""; Command::Type type = Command::UNKNOWN; const char* outcome = ""; const char* reason = ""; char result[288] = ""; uint32_t at = 0, calibration = 0, tare = 0; bool replayed = false; };

inline bool ackJson(const Ack& a, const char* device, const char* boot, char* out, size_t size) {
  Text t(out, size);
  t.f("{\"schema\":1,\"device_id\":\"%s\",\"command_id\":\"%s\",\"type\":\"%s\",\"boot_id\":\"%s\",\"outcome\":\"%s\",\"reason\":", device, a.id, Command::name(a.type), boot, a.outcome).str(a.reason);
  t.f(",\"replayed\":%s,\"at\":", a.replayed ? "true" : "false"); iso(t, a.at);
  t.f(",\"calibration_version\":%lu,\"tare_version\":%lu,\"result\":%s}", (unsigned long)a.calibration, (unsigned long)a.tare, *a.result ? a.result : "null");
  return t.ok;
}

/** Applies cloud commands at most once. Time is UTC seconds, 0 when the clock is not synchronised. */
class Commander {
 public:
  static constexpr int WINDOW_S = 60, TIMEOUT_S = 120, PREVIEW_TTL_S = 180, COMPARABLE_G = 100, STABLE_G = 150, MAX_BAD = 5;
  Tare tare = {}; char installation[RECORD_INSTALLATION] = ""; uint32_t pairingUntilMs = 0; bool pairing = false;
  const char* device = ""; char key[65] = "";  // key: pairing key derived from the setup code
  void (*randomBytes)(uint8_t*, size_t) = nullptr;

  Commander(Store& s, const Calibration& c) : store(s), cal(c) {}
  void begin() { loadTare(store, tare); size_t n = store.get("install", installation, sizeof installation); installation[n < sizeof installation ? n : 0] = 0; }
  bool pairingOpen(uint32_t ms) { if (pairing && (int32_t)(ms - pairingUntilMs) >= 0) pairing = false; return pairing; }
  bool measuring() const { return active; }

  /** True when `out` must be sent now. A preview answers later, from second(). */
  bool handle(const Command& c, uint32_t now, uint32_t ms, Ack& out) {
    if (!strcmp(c.id, tare.command)) return applied(c, out, true);  // survives a restart: the tare keeps its command id
    for (Ack& a : memory) if (!strcmp(a.id, c.id)) { out = a; out.replayed = true; return true; }
    if (active && !strcmp(job.id, c.id)) return false;
    if (!now) return finish(c, "rejected", "clock_not_synchronised", now, out);
    if (now >= c.expires) return finish(c, "expired", "expired", now, out);
    bool forInstallation = c.type == Command::PREVIEW || c.type == Command::CONFIRM;
    if (forInstallation && (!*installation || strcmp(c.installation, installation))) return finish(c, "rejected", "installation_mismatch", now, out);
    switch (c.type) {
      case Command::PREVIEW: return beginPreview(c, now, out);
      case Command::CONFIRM: return confirm(c, now, out);
      case Command::INSTALL:
        if (strcmp(c.target, installation)) {
          if (*c.target && !plainId(c.target, sizeof installation)) return finish(c, "rejected", "installation_id_unsupported", now, out);
          if (!store.put("install", c.target, strlen(c.target) + 1)) return finish(c, "rejected", "storage_error", now, out);
          strcpy(installation, c.target); ready = false; active = false;  // a tare never follows the scale to another hive
        }
        return finish(c, "applied", "", now, out);
      case Command::CLAIM: {
        if (!pairingOpen(ms)) return finish(c, "rejected", "pairing_closed", now, out);
        pairing = false;  // one answer per button press
        char message[128], proof[65];
        snprintf(message, sizeof message, "%s:%s", device, c.token); hmacHex(key, message, proof);
        Ack& a = fresh(c, "applied", "", now); snprintf(a.result, sizeof a.result, "{\"proof\":\"%s\"}", proof);
        out = a; return true;
      }
      default: return finish(c, "rejected", "unsupported", now, out);
    }
  }

  /** Feed every second. True when a running preview has finished and `out` must be sent. */
  bool second(const Second& s, uint32_t now, Ack& out) {
    recent = s.whole ? recent < 10 ? recent + 1 : 10 : 0;
    memmove(last, last + 1, 9 * sizeof *last); last[9] = s.gross();
    if (!active) return false;
    ++elapsed;
    if (!s.whole) { if (++bad > MAX_BAD) return stop("support_missing", now, out); }
    else { if (count == WINDOW_S) { memmove(g, g + 1, (WINDOW_S - 1) * sizeof *g); --count; } g[count++] = (float)s.gross(); }
    if (count == WINDOW_S) {
      float lo = g[0], hi = lo; double sum = 0;
      for (float x : g) { if (x < lo) lo = x; if (x > hi) hi = x; sum += x; }
      if (hi - lo <= STABLE_G) {
        active = false; ready = true;
        previewMass = (int32_t)lround(sum / WINDOW_S); previewExpires = now + PREVIEW_TTL_S;
        uint8_t random[16]; randomBytes(random, sizeof random); hex(random, sizeof random, token);
        Ack& a = fresh(job, "applied", "", now); Text t(a.result, sizeof a.result);
        t.f("{\"preview_token\":\"%s\",\"mass_g\":%ld,\"range_g\":%ld,\"valid_seconds\":%d,\"measured_at\":", token, (long)previewMass, lround(hi - lo), WINDOW_S);
        iso(t, now); t.f(",\"expires_at\":"); iso(t, previewExpires);
        t.f(",\"calibration_version\":%lu,\"tare_version\":%lu}", (unsigned long)previewCal, (unsigned long)tare.version);
        out = a; return true;
      }
    }
    return elapsed >= TIMEOUT_S && stop("unstable", now, out);
  }

 private:
  Store& store; const Calibration& cal;
  Ack memory[8]; int at = 0;
  Command job; bool active = false, ready = false; int elapsed = 0, count = 0, bad = 0, recent = 0;
  float g[WINDOW_S]; double last[10] = {};
  char token[33] = ""; int32_t previewMass = 0; uint32_t previewExpires = 0, previewCal = 0;

  Ack& fresh(const Command& c, const char* outcome, const char* reason, uint32_t now) {
    Ack& a = memory[at++ % 8]; a = Ack();
    strcpy(a.id, c.id); a.type = c.type; a.outcome = outcome; a.reason = reason; a.at = now; a.calibration = cal.revision; a.tare = tare.version;
    return a;
  }
  bool finish(const Command& c, const char* outcome, const char* reason, uint32_t now, Ack& out) { out = fresh(c, outcome, reason, now); return true; }
  bool stop(const char* reason, uint32_t now, Ack& out) { active = false; return finish(job, "rejected", reason, now, out); }
  bool applied(const Command& c, Ack& out, bool replayed) {
    out = fresh(c, "applied", "", tare.applied); out.replayed = replayed;
    Text t(out.result, sizeof out.result); t.f("{\"tare_version\":%lu,\"mass_g\":%ld,\"applied_at\":", (unsigned long)tare.version, (long)tare.mass);
    iso(t, tare.applied); t.f("}");
    return true;
  }
  bool beginPreview(const Command& c, uint32_t now, Ack& out) {
    if (active) return finish(c, "rejected", "busy", now, out);
    if (recent < 2) return finish(c, "rejected", "support_missing", now, out);
    if (c.calibration != cal.revision) return finish(c, "rejected", "calibration_changed", now, out);
    job = c; previewCal = cal.revision; active = true; ready = false; elapsed = count = bad = 0;
    return false;
  }
  bool confirm(const Command& c, uint32_t now, Ack& out) {
    double mass = 0; for (double x : last) mass += x / 10;
    const char* reason = !ready || !same(token, c.token) ? "preview_unknown" : now >= previewExpires ? "preview_expired" : recent < 10 ? "support_missing"
      : c.calibration != previewCal || previewCal != cal.revision ? "calibration_changed" : c.tare != tare.version ? "tare_changed"
      : fabs(mass - previewMass) > COMPARABLE_G ? "mass_changed" : "";
    if (*reason) return finish(c, "rejected", reason, now, out);
    ready = false;  // a token works once
    Tare t = {}; t.version = tare.version + 1; t.mass = previewMass; t.applied = now; t.calibration = cal.revision;
    strcpy(t.command, c.id); strcpy(t.installation, installation);
    if (!saveTare(store, t)) return finish(c, "rejected", "storage_error", now, out);
    tare = t;
    return applied(c, out, false);
  }
};

}  // namespace hive
