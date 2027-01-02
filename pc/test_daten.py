"""python test_daten.py : prueft Datensammlung, Board-Zeile und MCP-Server ohne Board."""
import datetime, json, os, subprocess, sys, tempfile, time

tmp = tempfile.mkdtemp()
os.environ["CLAUDE_LIGHT_STATE"] = state = os.path.join(tmp, "state")
os.environ["CLAUDE_LIGHT_SESSIONS"] = own = os.path.join(tmp, "sessions")
os.environ["CLAUDE_LIGHT_PROJECTS"] = projects = os.path.join(tmp, "projects")
os.environ["CLAUDE_LIGHT_APP"] = app = os.path.join(tmp, "app")
for d in (state, own, os.path.join(projects, "p"), app):
    os.makedirs(d)
import claude_light as cl, daten
cl.process_name = lambda pid: "claude.exe"
HERE = os.path.dirname(os.path.abspath(__file__))
now = datetime.datetime.now().astimezone()


def answer(mid, out, window=0, sid="a", side=False, ago=0):
    return json.dumps({"type": "assistant", "sessionId": sid, "requestId": "r" + mid,
                       "isSidechain": side, "timestamp": (now - datetime.timedelta(days=ago)).isoformat(),
                       "message": {"id": mid, "usage": {
                           "input_tokens": 10, "cache_read_input_tokens": window,
                           "cache_creation_input_tokens": 0, "output_tokens": out}}}) + "\n"


def ok(cond, what):
    assert cond, what
    print("ok", what)


path = os.path.join(projects, "p", "a.jsonl")
with open(path, "w") as f:
    f.write(answer("m0", 7000, ago=1))                        # gestern
    f.write(answer("m1", 5, 1000) + answer("m1", 300, 1000))  # dieselbe Antwort in zwei Teilen
    f.write(answer("m2", 50, 90000, side=True))               # Subagent
    f.write('{"type":"cost-state","sessionId":"a","totalCostUSD":1.5}\n')
    f.write('kaputt\n{"type":"user","message":{"content":"usage"}}\n')
u = daten.Usage()
u.update()
today = now.date()
ok(u.days[today]["output_tokens"] == 350 and u.days[today]["answers"] == 2, "Teile einer Antwort zaehlen einmal")
ok(u.context["a"] == 1010, "Kontext ohne Subagent")
ok(u.cost["a"] == 1.5 and len(u.active[today]) == 1, "Kosten und Sitzungen")
with open(path, "a") as f:
    f.write(answer("m3", 100, 500000) + answer("m4", 1)[:40])  # letzte Zeile erst halb da
u.update(); u.update()
ok(u.days[today]["output_tokens"] == 450 and u.context["a"] == 500010, "nur Neues gelesen, halbe Zeile wartet")


def claude(sid, status, name, ago=0):
    with open(os.path.join(own, sid + ".json"), "w") as f:
        json.dump(dict(pid=1, sessionId=sid, status=status, name=name,
                       statusUpdatedAt=(time.time() - ago) * 1000), f)


claude("a", "busy", "Alpha"); claude("b", "waiting", "Bäta " * 9); claude("c", "idle", "Gamma")
with open(os.path.join(state, "a.json"), "w") as f:
    json.dump({"state": "work", "time": time.time(), "window": 1000000}, f)
s = daten.snapshot(u)
ok(s["n"] == [3, 1, 1] and [x[0] for x in s["ses"]] == ["I", "W", "D"], "Sitzungen, dringendste zuerst")
ok(s["ses"][1] == ["W", 50, "Alpha"] and s["ses"][0][1] == -1, "Kontext in Prozent, ohne Fenster -1")
ok(s["tok"] == 450 and s["wk7"][-2:] == [7, 0] and "h5" not in s, "Verbrauch, kein Plan-Messpunkt")


def plan(age, **u):
    with open(os.path.join(app, "plan-usage-history.json"), "w") as f:
        json.dump({"version": 2, "samples": [{"t": 1, "u": {"sd": 1}},
                                             {"t": (time.time() - age) * 1000, "u": u}]}, f)


plan(600, fh=44, sd=17); s = daten.snapshot(u)
ok((s["h5"], s["wk"], s["age"]) == (44, 17, 10), "Plan-Limits mit Alter")
plan(600, sd=17); ok(daten.snapshot(u)["h5"] is None, "Messpunkt ohne 5-Stunden-Wert")
plan(7 * 3600, fh=44, sd=17); ok("h5" not in daten.snapshot(u), "alter Messpunkt geht nicht ans Board")

TEXT = """You are currently using your subscription to power your Claude Code usage

Current session: 49% used · 3h 49m of 5h · resets Jan 2, 5:40pm (Europe/Berlin)
Current week (all models): 18% used · day 1 of 7 · resets Jan 9, 7am (Europe/Berlin)
Current week (Fable): 34% used · resets Jan 9, 7am (Europe/Berlin)

What's contributing to your usage?
  90%  Start fresh when you switch tasks
"""
at = datetime.datetime(2027, 1, 2, 13, 51).timestamp()
ok(daten.parse_usage(TEXT, at) == {"h5": 49, "h5r": 229, "wk": 18, "wkr": 9669, "wm": 34}, "/usage gelesen")
ok(daten.parse_usage("Estimated cost:  $0.0000\nUsage:  0 input, 0 output\n") == {}, "/usage mit API-Schluessel nennt keine Limits")
ok(daten.minutes_until("Jan 1, 2am", datetime.datetime(2026, 12, 31, 23).timestamp()) == 180, "Reset nach dem Jahreswechsel")
ok(daten.parse_usage("Current session: 5% used\n") == {"h5": 5}, "ohne Reset-Angabe nur Prozent")
plan(600, fh=44, sd=17)
s = daten.snapshot(u, cli=(time.time() - 60, daten.parse_usage(TEXT, at)))
ok((s["h5"], s["wm"], s["h5r"], s["age"]) == (49, 34, 229, 1) and "src" not in s, "/usage ist frischer als die Datei der App")
s = daten.snapshot(u, cli=(time.time() - 3600, {"h5": 1}))
ok(s["h5"] == 44 and "wm" not in s, "Datei der App ist frischer")
ok(daten.snapshot(u, cli=(time.time(), {}))["h5"] == 44, "/usage ohne Limits: Datei der App")
with open(os.path.join(own, "p.json"), "w") as f:
    json.dump(dict(pid=1, sessionId="p", status="busy", cwd=os.path.join(state, "ABFRAGE"),
                   statusUpdatedAt=time.time() * 1000), f)
ok("p" not in cl.claude_status() and "a" in cl.claude_status(), "die eigene Limit-Abfrage ist keine Sitzung")
os.remove(os.path.join(own, "p.json"))

SERVER = os.path.join(HERE, "mcp_display.py")


def mcp(*calls):
    msgs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"}]
    msgs += [{"jsonrpc": "2.0", "id": i + 1, "method": m, "params": p} for i, (m, p) in enumerate(calls)]
    r = subprocess.run([sys.executable, "-S", SERVER], capture_output=True,
                       input="".join(json.dumps(m) + "\n" for m in msgs).encode())
    assert r.returncode == 0 and not r.stderr, r
    return [json.loads(x) for x in r.stdout.splitlines()]


r = mcp(("tools/list", {}), ("tools/call", {"name": "display_note", "arguments": {
    "text": "Tests\n42/42 " + "x" * 80, "progress": 250}}), ("nix", {}))
ok(len(r) == 4 and r[0]["result"]["protocolVersion"] == "2025-06-18", "MCP: Anmeldung, Mitteilung ohne Antwort")
ok(r[1]["result"]["tools"][0]["name"] == "display_note" and "error" in r[3], "MCP: Werkzeugliste, Unbekanntes")
s = daten.snapshot(u)
ok(s["msg"].startswith("Tests 42/42 x") and len(s["msg"]) == 40 and s["pro"] == 100, "Notiz gekuerzt im Abbild")
text = daten.line("w", s)
ok(json.loads(text)["s"] == "w" and text.isascii() and "\n" not in text and len(text) < 400,
   f"Board-Zeile: {len(text)} Zeichen, nur ASCII")
ok("msg" not in daten.snapshot(u, time.time() + 31 * 60), "Notiz laeuft ab")
cl.chat_working, cl.scripts_running = lambda: False, lambda own: False
ok(cl.combined() == "w", "Notiz und Fenstergroesse stoeren den Status nicht")
mcp(("tools/call", {"name": "display_note", "arguments": {"text": " "}}))
ok("msg" not in daten.snapshot(u) and not os.path.exists(os.path.join(state, "display.note")), "Notiz geloescht")


def hook(**kw):
    r = subprocess.run([sys.executable, "-S", os.path.join(HERE, "hook.py")], capture_output=True,
                       input=json.dumps(dict(session_id="h", **kw)).encode())
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b""), r
    with open(os.path.join(state, "h.json")) as f:
        return json.load(f)


W = {"context_window_size": 200000}
ok(hook(hook_event_name="UserPromptSubmit", context_window=W)["window"] == 200000, "Hook merkt sich das Fenster")
ok(hook(hook_event_name="Stop")["window"] == 200000, "und behaelt es ohne neue Angabe")
hook(hook_event_name="PermissionRequest", agent_id="x", context_window={"context_window_size": 5})
ok(hook(hook_event_name="PostToolUse", agent_id="x")["window"] == 200000, "Subagent aendert es nicht")
os.remove(os.path.join(state, "h.json"))
ok("window" not in hook(hook_event_name="UserPromptSubmit"), "ohne Angabe kein Feld")


with open(os.path.join(state, "c.json"), "w") as f:
    json.dump({"state": "wait", "time": time.time()}, f)
s = daten.snapshot(u)
ok(s["n"] == [3, 1, 2] and [x[0] for x in s["ses"]] == ["I", "I", "W"] and s["wd"] == now.weekday(), "Schlussfrage laut Hook zaehlt als Frage")
os.remove(os.path.join(state, "c.json"))

import anzeige
from anzeige import Board, GREEN, ORANGE, RED, BLACK, TRACK, LIGHT
LINE = {"s": "W", "n": [6, 2, 0], "ses": [["W", 33, "Claude-Code-Statusanzeig"], ["D", 87, "Bäta"]],
        "tok": 2274439, "wk7": [414, 289, 0, 2234, 2276, 4208, 2274], "wd": 5,
        "h5": 50, "h5r": 66, "wk": 18, "wkr": 9506, "wm": 34, "age": 0, "msg": "Tests 42/42", "pro": 60}
b, t0 = Board(), 1000.0
at = lambda px, x, y: px[y * 160 + x]
ok(at(b.draw(t0), 0, 0) == RED, "ohne PC: kein Dienst")
b.feed(LINE, t0); px = b.draw(t0)
ok(at(px, 0, 0) == GREEN and at(px, 56, 52) == LIGHT and at(px, 100, 52) == TRACK, "Uebersicht: Streifen und Balken bei 50 %")
seen = []
for _ in range(5):
    b.press(t0 + 1); seen.append(b.page); b.draw(t0 + 1)
ok(seen == [1, 2, 3, 4, 0], "Taste blaettert durch fuenf Seiten")
b.press(t0 + 2); b.draw(t0 + 40)
ok(b.page == 0, "nach 30 s zurueck zur Uebersicht")
b.feed(dict(LINE, s="w", ses=[["I", -1, "Alpha"], ["W", 87, "Beta"]]), t0 + 50)
ok(at(b.draw(t0 + 50), 80, 79) == ORANGE, "Nachfrage fuellt das Display")
led = lambda dt: (b.led(t0 + 50 + dt)[0], round(b.led(t0 + 50 + dt)[1], 2))
ok([led(0), led(0.8), led(1.7), led(2.4), led(3.2)] == [(ORANGE, 0.08), (ORANGE, 1.0), (GREEN, 0.08), (GREEN, 1.0), (ORANGE, 0.08)],
   "LED wie am Board: ein Puls orange, dann einer in der zweiten Farbe")
b.press(t0 + 51)
ok(at(b.draw(t0 + 51), 80, 79) == BLACK and b.page == 0, "Taste nimmt die Nachfrage weg")
b.feed(dict(LINE, s="W"), t0 + 52); b.feed(dict(LINE, s="I"), t0 + 53)
ok(at(b.draw(t0 + 53), 80, 79) == ORANGE, "eine neue Nachfrage kommt wieder")
b.feed(dict(LINE, s="0"), t0 + 54)
ok(b.led(t0 + 54) == (None, 0.0) and at(b.draw(t0 + 54), 0, 0) == anzeige.DIM, "im Blick: LED aus, Anzeige bleibt")
b.feed(dict(LINE, s="W"), t0 + 55); b.feed(dict(LINE, s="W"), t0 + 56)
ok([round(b.led(t0 + 55 + dt)[1], 2) for dt in (0, 1.25, 2.5)] == [0.08, 1.0, 0.08] and b.led(t0 + 56)[0] == GREEN,
   "gruen pulsiert in 2,5 s, gleicher Status faengt nicht neu an")
b.feed(dict(LINE, s="D"), t0 + 57)
ok(b.led(t0 + 59) == (anzeige.BLUE, 1.0), "blau pulsiert in 4 s")
for p in range(1, 5):
    b.page, b.last_press = p, t0 + 57
    assert at(b.draw(t0 + 57), 0, 40) == anzeige.BLUE, p
ok(True, "farbiger Balken vorn auf jeder Seite")
b.page = 0
b.feed(dict(LINE, s="E"), t0 + 58)
ok(b.led(t0 + 58.3) == (RED, 1.0), "Fehler: Dauerrot")
ok(at(b.draw(t0 + 70), 0, 0) == RED, "10 s ohne Zeile: kein Dienst")
b.feed({"s": "D"}, t0 + 80)
for p in range(5):
    b.page = p; b.last_press = t0 + 80; b.draw(t0 + 80)
ok(True, "alle Seiten zeichnen auch ohne Daten")
if Board.font:
    a, ae = Board(), Board()
    a.text(0, 0, 2, GREEN, "a"); ae.text(0, 0, 2, GREEN, "ä")
    ok(a.px.count(GREEN) > 20 and ae.px != a.px and ae.px.count(GREEN) > 20, "Schrift der Firmware, auch Umlaute")
else:
    print("-- Schrift fehlt: Firmware einmal bauen (python -m platformio run -d firmware -e tdongle)")
rec = anzeige.Recorder(os.path.join(tmp, "aufnahme"))
for i, letter in enumerate("WWWDD"):
    rec.add(dict(LINE, s=letter, tok=i), t0 + i)
rec.add(dict(LINE, s="D", tok=9), t0 + 40)
with open(os.path.join(tmp, "aufnahme", time.strftime("%Y-%m-%d.jsonl", time.localtime(t0)))) as f:
    got = [json.loads(x) for x in f]
ok([(r["s"], r["tok"]) for r in got] == [("W", 0), ("D", 3), ("D", 9)], "Aufnahme: bei Wechsel sofort, sonst alle 30 s")
ok("\u00b7" in anzeige.tooltip(LINE, "W") and "kein Dienst" in anzeige.tooltip({}, "X"), "Text am Symbol")


class Port:
    def __init__(self, data): self.data = data
    def read(self, n): out, self.data = self.data[:n], self.data[n:]; return out


ok(cl.is_ours(Port(b"x\nclaude-status 1 X\n"), 0.3) == 1, "altes Board: Version 1")
ok(cl.is_ours(Port(b"claude-status 12 W\n"), 0.3) == 12 and cl.is_ours(Port(b"hallo\n"), 0.3) == 0, "neues und fremdes Board")
