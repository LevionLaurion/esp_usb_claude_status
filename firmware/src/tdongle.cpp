// Claude-Statusanzeige auf dem LILYGO T-Dongle-S3: Display 160x80 (ST7735), eine LED (APA102),
// eine Taste. Der PC schickt je Aenderung eine JSON-Zeile, ihr Aufbau steht in pc/daten.py.
// Ein einzelner Buchstabe wie beim XIAO geht auch, dann bleiben die Seiten leer.
//
// Seiten: Uebersicht, Limits, Sitzungen, Verbrauch, Notiz. Die Taste blaettert, nach 30 s
// geht es zurueck zur Uebersicht. Fragt eine Sitzung, kommt von selbst die Seite "Frage".
// pc/anzeige.py zeichnet dieselben Seiten am PC nach. Wer hier etwas aendert, aendert es dort.
//
// NOCH NICHT AM GERAET GEPRUEFT. Beim ersten Start zeigt der Farbtest rot, gruen, blau mit
// Beschriftung. Stimmen Farben oder Lage nicht: ROTATION (1 oder 3) und PANEL unten aendern.
#include <Arduino.h>
#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ST7735.h>
#include <ArduinoJson.h>
#include <math.h>

const int PIN_MOSI = 3, PIN_SCLK = 5, PIN_CS = 4, PIN_DC = 2, PIN_RST = 1, PIN_BL = 38;
const int PIN_LED_DATA = 40, PIN_LED_CLOCK = 39, PIN_BUTTON = 0;
const uint8_t ROTATION = 1;                  // 3 = auf dem Kopf
const uint8_t PANEL = INITR_MINI160x80_PLUGIN;  // Versatz 26/1, invertiert, BGR wie bei LilyGO
const uint32_t PC_TIMEOUT_MS = 10000, PAGE_BACK_MS = 30000;
const float LED_BRIGHTNESS = 0.3f;
const float ORANGE_GREEN = 0.25f, MAGENTA_BLUE = 0.60f;

constexpr uint16_t rgb(uint32_t c) {
  return ((c >> 19) & 0x1F) << 11 | ((c >> 10) & 0x3F) << 5 | ((c >> 3) & 0x1F);
}
const uint16_t BLACK = 0, WHITE = rgb(0xEFEFEF), LIGHT = rgb(0xD1D1D1), GRAY = rgb(0xB3B3B3),
               DIM = rgb(0x878787), TRACK = rgb(0x2C2C2C), GREEN = rgb(0x97C459),
               ORANGE = rgb(0xEF9F27), BLUE = rgb(0x378ADD), MAGENTA = rgb(0xD4537E),
               RED = rgb(0xE24B4A), DARK = rgb(0x412402);

Adafruit_ST7735 tft(&SPI, PIN_CS, PIN_DC, PIN_RST);
GFXcanvas16 g(160, 80);                      // erst hier zeichnen, dann am Stueck zeigen

struct Session { char status; int ctx; char name[25]; };
char state = 'X';                            // W I D E 0 w d S s, X = kein PC
int nOpen = 0, nWork = 0, nAsk = 0, sessions = 0;
Session ses[4];
uint32_t tok = 0, wk7[7] = {0};
int weekday = 0;                             // 0 = Montag, gilt fuer den letzten Balken
int h5 = -1, h5r = -1, wk = -1, wkr = -1, wm = -1, pro = -1;
char msg[41] = "";

enum Page { OVERVIEW, LIMITS, SESSIONS, USAGE, NOTE, PAGES };
int page = OVERVIEW;
bool asking = false, askSeen = false, dirty = true;
uint32_t lastRx = 0, lastHello = 0, lastDraw = 0, lastPress = 0, stateSince = 0, askSince = 0;
char line[768];
size_t lineLen = 0;
bool inLine = false;

// ---- Text: eingebaute Schrift 6x8, Umlaute liegen dort nach Codepage 437 ----

void toCp437(const char *utf8, char *out, size_t size) {
  size_t n = 0;
  for (const uint8_t *p = (const uint8_t *)utf8; *p && n + 1 < size; p++) {
    uint8_t c = *p;
    if (c < 0x80) { out[n++] = c; continue; }
    if (c == 0xC3 && p[1]) {
      switch (*++p) {
        case 0xA4: c = 0x84; break;  case 0xB6: c = 0x94; break;  case 0xBC: c = 0x81; break;
        case 0x84: c = 0x8E; break;  case 0x96: c = 0x99; break;  case 0x9C: c = 0x9A; break;
        case 0x9F: c = 0xE1; break;  default: c = '?';
      }
      out[n++] = c;
      continue;
    }
    while ((p[1] & 0xC0) == 0x80) p++;       // Rest eines anderen Zeichens ueberspringen
    out[n++] = '?';
  }
  out[n] = 0;
}

void text(int x, int y, int size, uint16_t color, const char *s) {
  g.setTextSize(size);
  g.setTextColor(color);
  g.setCursor(x, y);
  g.print(s);
}

void textR(int right, int y, int size, uint16_t color, const char *s) {
  text(right - (int)strlen(s) * 6 * size, y, size, color, s);
}

void bar(int x, int y, int w, int h, int pct) {
  g.fillRect(x, y, w, h, TRACK);
  if (pct < 0) return;
  if (pct > 100) pct = 100;
  g.fillRect(x, y, w * pct / 100, h, pct >= 90 ? RED : pct >= 70 ? ORANGE : LIGHT);
}

void dot(int x, int y, uint16_t color) {
  g.fillRect(x + 1, y, 4, 6, color);
  g.fillRect(x, y + 1, 6, 4, color);
}

void percent(char *out, size_t size, int pct) {
  if (pct < 0) snprintf(out, size, "-"); else snprintf(out, size, "%d%%", pct);
}

uint16_t colorOf(char s) {
  switch (s) {
    case 'W': return GREEN;
    case 'I': case 'w': case 'd': case 's': return ORANGE;
    case 'D': return BLUE;
    case 'S': return MAGENTA;
    case 'E': case 'X': return RED;
    default:  return DIM;
  }
}

// ---- Seiten ----

void pageOverview() {
  char t[32];
  char s = state;
  if (s == '0') s = nWork ? 'W' : 'D';       // Lampe aus, die Anzeige bleibt
  uint16_t c = state == '0' ? DIM : colorOf(state);
  if (asking) snprintf(t, sizeof t, "Frage");
  else if (s == 'W') snprintf(t, sizeof t, nWork > 1 ? "%d arbeiten" : nWork ? "%d arbeitet" : "arbeitet", nWork);
  else if (s == 'S') snprintf(t, sizeof t, "Skript");
  else if (s == 'E') snprintf(t, sizeof t, "Fehler");
  else snprintf(t, sizeof t, state == '0' ? "Leerlauf" : "fertig");
  text(10, 3, 2, c, t);
  snprintf(t, sizeof t, "/%d", nOpen);
  textR(158, 11, 1, GRAY, t);
  if (sessions) text(10, 23, 1, WHITE, ses[0].name);
  const char *label[3] = {"Kontext", "5 Std.", "Woche"};
  int value[3] = {sessions ? ses[0].ctx : -1, h5, wk};
  for (int i = 0; i < 3; i++) {
    int y = 38 + i * 14;
    text(10, y, 1, GRAY, label[i]);
    bar(56, y, 68, 7, value[i]);
    percent(t, sizeof t, value[i]);
    textR(158, y, 1, WHITE, t);
  }
}

void pageAsk(uint32_t now) {
  char t[32];
  g.fillScreen(ORANGE);
  text(6, 4, 3, DARK, "Frage");
  for (int i = 0; i < sessions; i++)
    if (ses[i].status == 'I') {
      if (strlen(ses[i].name) <= 12) text(6, 32, 2, DARK, ses[i].name);
      else text(6, 36, 1, DARK, ses[i].name);
      break;
    }
  uint32_t min = (now - askSince) / 60000;
  if (min) snprintf(t, sizeof t, "wartet seit %lu min", (unsigned long)min);
  else snprintf(t, sizeof t, "wartet seit eben");
  text(6, 54, 1, DARK, t);
  if (nWork) {
    snprintf(t, sizeof t, nWork > 1 ? "+%d arbeiten" : "+%d arbeitet", nWork);
    textR(156, 68, 1, DARK, t);
  }
}

void span(char *out, size_t size, const char *label, int minutes) {
  if (minutes < 0) snprintf(out, size, "%s", label);
  else if (minutes < 120) snprintf(out, size, "%s noch %d min", label, minutes);
  else if (minutes < 2880) snprintf(out, size, "%s noch %d h", label, minutes / 60);
  else snprintf(out, size, "%s noch %d T", label, minutes / 1440);
}

void pageLimits() {
  if (h5 < 0 && wk < 0) { text(10, 30, 1, GRAY, "keine Limits"); return; }
  char label[3][32], t[8];
  span(label[0], 32, "5 Std.", h5r);
  span(label[1], 32, "Woche", wkr);
  snprintf(label[2], 32, "Woche Modell");
  int value[3] = {h5, wk, wm};
  for (int i = 0; i < 3; i++) {
    int y = 2 + i * 26;
    if (value[i] < 0) continue;
    text(10, y + 1, 1, GRAY, label[i]);
    percent(t, sizeof t, value[i]);
    textR(156, y, 2, WHITE, t);
    bar(10, y + 18, 146, 6, value[i]);
  }
}

void pageSessions() {
  if (!sessions) { text(10, 30, 1, GRAY, "keine Sitzung"); return; }
  char t[8], name[16];
  for (int i = 0; i < sessions; i++) {
    int y = 2 + i * 19;
    dot(9, y + 4, colorOf(ses[i].status));
    snprintf(name, sizeof name, "%s", ses[i].name);
    text(19, y + 3, 1, WHITE, name);
    bar(112, y + 4, 24, 5, ses[i].ctx);
    percent(t, sizeof t, ses[i].ctx);
    textR(158, y + 3, 1, GRAY, t);
  }
}

void pageUsage() {
  char t[16];
  if (tok >= 10000000) snprintf(t, sizeof t, "%lu,%lu", (unsigned long)(tok / 1000000), (unsigned long)(tok % 1000000 / 100000));
  else if (tok >= 1000000) snprintf(t, sizeof t, "%lu,%02lu", (unsigned long)(tok / 1000000), (unsigned long)(tok % 1000000 / 10000));
  else snprintf(t, sizeof t, "%lu", (unsigned long)(tok / 1000));
  text(10, 6, 3, WHITE, t);                  // hoechstens vier Zeichen, daneben die Balken
  text(10, 34, 1, GRAY, tok >= 1000000 ? "Mio. Tokens" : "Tsd. Tokens");
  text(10, 46, 1, DIM, "heute");
  uint32_t top = 1;
  for (uint32_t v : wk7) top = max(top, v);
  for (int i = 0; i < 7; i++) {
    int x = 86 + i * 10, h = (int)(44 * wk7[i] / top);
    if (wk7[i] && !h) h = 1;
    uint16_t c = i == 6 ? WHITE : DIM;
    g.fillRect(x, 64 - h, 8, h, c);
    char day[2] = {"MDMDFSS"[(weekday + 1 + i) % 7], 0};
    text(x + 1, 70, 1, c, day);
  }
}

void pageNote() {
  text(10, 2, 1, GRAY, "Notiz");
  if (!msg[0]) { text(10, 30, 1, DIM, "keine Notiz"); return; }
  if (strlen(msg) <= 12) text(10, 22, 2, WHITE, msg);
  else {
    size_t cut = min(strlen(msg), (size_t)24);
    if (strlen(msg) > 24)                    // am Wortende umbrechen
      for (size_t i = 24; i > 0; i--) if (msg[i] == ' ') { cut = i; break; }
    char part[25];
    snprintf(part, sizeof part, "%.*s", (int)cut, msg);
    text(10, 20, 1, WHITE, part);
    const char *rest = msg + cut;
    while (*rest == ' ') rest++;
    snprintf(part, sizeof part, "%s", rest);
    text(10, 32, 1, WHITE, part);
  }
  if (pro >= 0) {
    g.fillRect(10, 62, 146, 8, TRACK);
    g.fillRect(10, 62, 146 * min(pro, 100) / 100, 8, GREEN);
  }
}

void draw(uint32_t now) {
  g.fillScreen(BLACK);
  if (state == 'X') {
    g.fillRect(0, 0, 5, 80, RED);
    text(10, 3, 2, RED, "kein Dienst");
    text(10, 26, 1, GRAY, "PC-Programm fehlt");
  } else if (asking && !askSeen) pageAsk(now);
  else {
    g.fillRect(0, 0, 5, 80, state == '0' ? DIM : colorOf(state));  // Statusfarbe auf jeder Seite
    if (page == LIMITS) pageLimits();
    else if (page == SESSIONS) pageSessions();
    else if (page == USAGE) pageUsage();
    else if (page == NOTE) pageNote();
    else pageOverview();
  }
  tft.drawRGBBitmap(0, 0, g.getBuffer(), 160, 80);
}

// ---- LED: wie die Lampe am XIAO ----

void led(float r, float green, float b) {
  uint8_t frame[12] = {0, 0, 0, 0, 0xFF, (uint8_t)(b * LED_BRIGHTNESS * 255),
                       (uint8_t)(green * LED_BRIGHTNESS * 255), (uint8_t)(r * LED_BRIGHTNESS * 255),
                       0xFF, 0xFF, 0xFF, 0xFF};
  for (uint8_t byte : frame) shiftOut(PIN_LED_DATA, PIN_LED_CLOCK, MSBFIRST, byte);
}

float pulse(uint32_t t, float periodMs) {
  float x = 0.5f - 0.5f * cosf(t * 2 * PI / periodMs);
  return 0.08f + 0.92f * x * x;
}

void showLed(uint32_t t) {
  float v;
  switch (state) {
    case 'W': v = pulse(t, 2500); led(0, v, 0); break;
    case 'I': v = pulse(t, 1200); led(v, ORANGE_GREEN * v, 0); break;
    case 'S': v = pulse(t, 2500); led(v, 0, MAGENTA_BLUE * v); break;
    case 'w': case 's': case 'd':
      v = pulse(t, 1600);
      if (t % 3200 < 1600) led(v, ORANGE_GREEN * v, 0);
      else if (state == 'w') led(0, v, 0);
      else if (state == 's') led(v, 0, MAGENTA_BLUE * v);
      else led(0, 0, v);
      break;
    case 'D': v = pulse(t, 4000); led(0, 0, v); break;
    case 'X': case 'E': led(1, 0, 0); break;   // Dauerrot wie die LED am XIAO
    default: led(0, 0, 0);
  }
}

// ---- Eingang ----

void setState(char c, uint32_t now) {
  if (c != state) { state = c; stateSince = now; dirty = true; }
  bool ask = strchr("Iwds", c) != nullptr;
  if (ask && !asking) { askSince = now; askSeen = false; }
  asking = ask;
  lastRx = now;
}

void parseLine(uint32_t now) {
  JsonDocument doc;
  if (deserializeJson(doc, line, lineLen)) return;
  const char *s = doc["s"] | "";
  if (!s[0] || !strchr("WIDE0wdSs", s[0])) return;
  nOpen = doc["n"][0] | 0; nWork = doc["n"][1] | 0; nAsk = doc["n"][2] | 0;
  sessions = 0;
  for (JsonArray row : doc["ses"].as<JsonArray>()) {
    if (sessions == 4) break;
    const char *status = row[0] | "D";
    ses[sessions].status = status[0];
    ses[sessions].ctx = row[1] | -1;
    toCp437(row[2] | "", ses[sessions].name, sizeof ses[0].name);
    sessions++;
  }
  tok = doc["tok"] | 0;
  for (int i = 0; i < 7; i++) wk7[i] = doc["wk7"][i] | 0;
  weekday = doc["wd"] | 0;
  h5 = doc["h5"] | -1; h5r = doc["h5r"] | -1; wk = doc["wk"] | -1; wkr = doc["wkr"] | -1;
  wm = doc["wm"] | -1; pro = doc["pro"] | -1;
  toCp437(doc["msg"] | "", msg, sizeof msg);
  dirty = true;
  setState(s[0], now);
}

void readSerial(uint32_t now) {
  while (Serial.available()) {
    char c = Serial.read();
    if (inLine) {
      if (c == '\n') { parseLine(now); inLine = false; }
      else if (lineLen < sizeof line - 1) line[lineLen++] = c;
      else inLine = false;                   // zu lang, verwerfen
    } else if (c == '{') { inLine = true; lineLen = 0; line[lineLen++] = c; }
    else if (c && strchr("WIDE0wdSs", c)) setState(c, now);
  }
}

void colorTest() {
  const uint16_t color[3] = {rgb(0xFF0000), rgb(0x00FF00), rgb(0x0000FF)};
  const char *name[3] = {"rot", "gr\x81n", "blau"};
  g.fillScreen(BLACK);
  for (int i = 0; i < 3; i++) {
    g.fillRect(i * 54, 0, 52, 50, color[i]);
    text(i * 54 + 2, 58, 1, WHITE, name[i]);
  }
  text(2, 70, 1, GRAY, "oben links");
  g.drawRect(0, 0, 160, 80, WHITE);
  tft.drawRGBBitmap(0, 0, g.getBuffer(), 160, 80);
  led(1, 0, 0); delay(500); led(0, 1, 0); delay(500); led(0, 0, 1); delay(500); led(0, 0, 0);
}

void setup() {
  Serial.begin(115200);
  Serial.setTxTimeoutMs(0);                  // ohne PC nicht blockieren
  pinMode(PIN_BUTTON, INPUT_PULLUP);
  pinMode(PIN_LED_DATA, OUTPUT);
  pinMode(PIN_LED_CLOCK, OUTPUT);
  pinMode(PIN_BL, OUTPUT);
  digitalWrite(PIN_BL, HIGH);                // Beleuchtung aus, sie ist bei LOW an
  SPI.begin(PIN_SCLK, -1, PIN_MOSI, PIN_CS);
  tft.initR(PANEL);
  tft.setRotation(ROTATION);
  g.setTextWrap(false);
  g.cp437(true);
  g.fillScreen(BLACK);
  tft.drawRGBBitmap(0, 0, g.getBuffer(), 160, 80);
  digitalWrite(PIN_BL, LOW);
  colorTest();
}

void loop() {
  uint32_t now = millis();
  readSerial(now);
  if (state != 'X' && now - lastRx > PC_TIMEOUT_MS) { state = 'X'; asking = false; dirty = true; }

  static bool down = false;
  bool pressed = digitalRead(PIN_BUTTON) == LOW;
  if (pressed && !down && now - lastPress > 150) {
    lastPress = now;
    if (asking && !askSeen) { askSeen = true; page = OVERVIEW; }
    else page = (page + 1) % PAGES;
    dirty = true;
  }
  down = pressed;
  if (page != OVERVIEW && now - lastPress > PAGE_BACK_MS) { page = OVERVIEW; dirty = true; }

  if (now - lastHello >= 1000) {             // daran erkennt das PC-Programm das Board
    lastHello = now;
    Serial.printf("claude-status 2 %c\n", state);
  }
  if (dirty || now - lastDraw >= 1000) {     // jede Sekunde wegen der Wartezeit
    dirty = false;
    lastDraw = now;
    draw(now);
  }
  showLed(now - stateSince);
  delay(10);
}
