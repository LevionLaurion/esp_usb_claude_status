// Claude-Statusanzeige. Der PC schickt jede Sekunde einen Buchstaben:
//   W arbeitet (gruen)   D Leerlauf (blau)   I Nachfrage (orange)
//   E Fehler (rot)       0 aus
//   w wartet, andere arbeiten: orange und gruen im Wechsel
//   d wartet, andere fertig:   orange und blau im Wechsel
//   S nur ein Skript laeuft, Claude nicht (magenta)
//   s wartet, Skript laeuft:   orange und magenta im Wechsel
//   T Farbtest (rot, gruen, blau)
// Bleibt der PC 10 s still, gilt X = kein Dienst (rot).
//
// RGB-LED mit GEMEINSAMER KATHODE, vier Loecher nebeneinander:
//   D10 rot (220 Ohm), D9 Kathode (langes Bein), D8 gruen (100), D7 blau (100)
// D9 liegt fest auf LOW und dient als Masse. Das sind hoechstens rund 15 mA.
#include <Arduino.h>
#include <driver/gpio.h>
#include <math.h>

const int PIN_R = D10, PIN_K = D9, PIN_G = D8, PIN_B = D7;
const int PIN_ONBOARD = 21;           // gelbe LED auf dem Board, LOW = an
const uint32_t PC_TIMEOUT_MS = 10000;
const float BRIGHTNESS = 0.5f;        // Gesamthelligkeit, 1.0 = voll
const float ORANGE_GREEN = 0.10f;     // Gruenanteil im Orange: mehr = gelber, weniger = roeter
const float MAGENTA_BLUE = 0.60f;     // Blauanteil im Magenta: mehr = violetter, weniger = roeter

char state = 'X';
uint32_t lastRx = 0, lastHello = 0, stateSince = 0;

void show(float r, float g, float b, float onboard) {
  r *= BRIGHTNESS; g *= BRIGHTNESS; b *= BRIGHTNESS; onboard *= BRIGHTNESS;
  analogWrite(PIN_R, (int)(r * 255));
  analogWrite(PIN_G, (int)(g * 255));
  analogWrite(PIN_B, (int)(b * 255));
  analogWrite(PIN_ONBOARD, 255 - (int)(onboard * 255));
}

// weiches Pulsieren zwischen 8 und 100 Prozent
float pulse(uint32_t t, float periodMs) {
  float x = 0.5f - 0.5f * cosf(t * 2 * PI / periodMs);
  return 0.08f + 0.92f * x * x;
}

void colorTest() {
  show(1, 0, 0, 1); delay(400);
  show(0, 1, 0, 0); delay(400);
  show(0, 0, 1, 1); delay(400);
  show(0, 0, 0, 0);
}

void setup() {
  Serial.begin(115200);
  Serial.setTxTimeoutMs(0);           // ohne PC nicht blockieren
  pinMode(PIN_K, OUTPUT);
  digitalWrite(PIN_K, LOW);
  show(0, 0, 0, 0);                   // erst PWM einrichten, dann Treiberstufe
  // Rot hat 220 Ohm. Gruen und Blau noch ohne Widerstand, deshalb schwaechste
  // Stufe (rund 5 mA). Notloesung, ersetzt keine Vorwiderstaende.
  for (int pin : {PIN_G, PIN_B}) {
    esp_err_t e = gpio_set_drive_capability((gpio_num_t)digitalPinToGPIONumber(pin), GPIO_DRIVE_CAP_0);
    if (e != ESP_OK) Serial.println("Treiberstufe nicht gesetzt");
  }
  colorTest();
}

void loop() {
  uint32_t now = millis();
  while (Serial.available()) {
    char c = Serial.read();
    if (c == 'T') { colorTest(); now = millis(); lastRx = now; }
    else if (strchr("WIDE0wdSs", c) && c) {
      if (c != state) { state = c; stateSince = now; }
      lastRx = now;
    }
  }
  if (now - lastRx > PC_TIMEOUT_MS) state = 'X';

  if (now - lastHello >= 1000) {      // daran erkennt das PC-Programm das Board
    lastHello = now;
    Serial.printf("claude-status 1 %c\n", state);
  }

  uint32_t t = now - stateSince;
  switch (state) {
    case 'W': {                       // gruen, pulsiert langsam
      float v = pulse(t, 2500);
      show(0, 0.25f * v, 0, v);
      break;
    }
    case 'I': {                       // orange, pulsiert schneller
      float v = pulse(t, 1200);
      show(v, ORANGE_GREEN * v, 0, v);
      break;
    }
    case 'S': {                       // magenta, pulsiert wie gruen
      float v = pulse(t, 2500);
      show(v, 0, MAGENTA_BLUE * v, v);
      break;
    }
    case 'w':
    case 's':
    case 'd': {                       // je ein Puls orange, dann die zweite Farbe
      float v = pulse(t, 1600);       // Farbwechsel immer an der dunklen Stelle
      if (t % 3200 < 1600) show(v, ORANGE_GREEN * v, 0, v);
      else if (state == 'w') show(0, 0.25f * v, 0, 0);
      else if (state == 's') show(v, 0, MAGENTA_BLUE * v, 0);
      else show(0, 0, v, 0);
      break;
    }
    case 'D': {                       // blau, pulsiert sehr ruhig
      float v = pulse(t, 4000);
      show(0, 0, v, v);
      break;
    }
    case 'X':
    case 'E': show(1, 0, 0, t % 200 < 100); break;    // rot, Board-LED flackert
    default:  show(0, 0, 0, 0);
  }
  delay(10);
}
