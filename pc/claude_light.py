"""Fasst den Status aller Claude-Sitzungen zusammen und schickt ihn an den XIAO.

  python claude_light.py              Board selbst suchen
  python claude_light.py --port COM5  festen Port nehmen
  python claude_light.py --dry-run    ohne Board, zeigt nur den Status
"""
import argparse, json, os, re, sys, time

from anwesenheit import claude_in_view, open_session, process_name
from chat import chat_working
from skripte import processes, running_scripts

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.environ.get("CLAUDE_LIGHT_STATE") or os.path.join(HERE, "..", "state")
# Claude Code fuehrt hier selbst Buch: je Sitzung status busy, idle oder waiting.
# Nicht dokumentiert, deshalb nur Ergaenzung. Fehlt es, gelten die Hooks allein.
SESSIONS_DIR = os.environ.get("CLAUDE_LIGHT_SESSIONS") or os.path.join(
    os.path.expanduser("~"), ".claude", "sessions")
# Von dort fragt daten.py die Plan-Limits ab. Das ist keine Sitzung des Benutzers.
POLL_DIR = os.path.normcase(os.path.abspath(os.path.join(STATE_DIR, "abfrage")))
LETTER = {"error": "E", "wait": "I", "work": "W", "script": "S", "done": "D"}
PRIORITY = ["error", "wait", "work", "script", "done"]
# Danach gilt ein Status als veraltet (Sekunden), z. B. nach einem Absturz.
MAX_AGE = {"error": 15 * 60, "wait": 4 * 3600, "work": 3600, "done": 15 * 60}
AGENT_MAX_AGE = 2 * 3600  # nur Notbremse; sonst raeumen SubagentStop und die Liste bei Stop auf


def claude_status():
    """{Sitzung: (status, seit, pid, name)} aller laufenden Claude-Prozesse."""
    out = {}
    try:
        names = os.listdir(SESSIONS_DIR)
    except OSError:
        return out
    for n in names:
        try:
            with open(os.path.join(SESSIONS_DIR, n), encoding="utf-8") as f:
                d = json.load(f)
            if os.path.normcase(os.path.abspath(d.get("cwd") or HERE)) == POLL_DIR:
                continue
            if process_name(int(d["pid"])) == "claude.exe":
                out[d["sessionId"]] = (d["status"], d["statusUpdatedAt"] / 1000, int(d["pid"]),
                                       d.get("name"))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


_scripts = (0, False)


def scripts_running(own):
    """Laeuft in einer Sitzung noch ein Skript? Fragt nur alle 3 s nach."""
    global _scripts
    if time.monotonic() - _scripts[0] > 3 or not _scripts[0]:
        try:
            children = processes()
            hit = any(running_scripts(pid, children) for _, _, pid, _ in own.values())
        except Exception:  # Zusatzanzeige, darf die Lampe nie anhalten
            hit = False
        _scripts = (time.monotonic(), hit)
    return _scripts[1]


def merge(hook, own):
    """Status einer Sitzung aus Hook-Eintrag und Claudes eigener Angabe."""
    state = hook.get("state")
    status, since = own[:2]
    if status == "busy":
        if state == "wait":  # Schlussfrage offen, aber im Hintergrund laeuft etwas
            return {"wait", "work"} if hook.get("before") == "done" else {"wait"}
        return {"work"}
    if status == "waiting" and state != "error":
        return {"wait"}
    if status == "idle" and state == "work" and since > hook.get("time", 0):
        return {"done"}  # Ende verpasst, z. B. abgebrochen
    return None


def combined(now=None, viewed=None):
    """viewed = Name der Sitzung, die der Benutzer vor sich hat. None = Claude nicht im Blick."""
    now = now or time.time()
    found, own, seen, asking = set(), claude_status(), set(), set()

    def add(sid, states):
        found.update(states)
        if "wait" in states:
            asking.add(sid)

    try:
        names = os.listdir(STATE_DIR)
    except OSError:
        names = []
    for n in names:
        if n.endswith(".agent"):  # laufender Subagent, auch wenn die Sitzung "fertig" ist
            try:
                if now - os.path.getmtime(os.path.join(STATE_DIR, n)) < AGENT_MAX_AGE:
                    found.add("work")
            except OSError:
                pass
            continue
        if not n.endswith(".json"):
            continue
        try:
            with open(os.path.join(STATE_DIR, n), encoding="utf-8") as f:
                d = json.load(f)
            sid = n[:-5]
            seen.add(sid)
            both = merge(d, own[sid]) if sid in own else None
            if both:
                add(sid, both)
            elif now - d["time"] < MAX_AGE[d["state"]]:
                add(sid, {d["state"]})
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for sid, status in own.items():  # Sitzungen, von denen kein Hook kam
        if sid not in seen:
            add(sid, merge({}, status) or set())
    if viewed is not None:  # Claude im Blick: LED aus, ausser eine nicht offene Sitzung fragt
        return "I" if any(sid not in own or own[sid][3] != viewed for sid in asking) else "0"
    # Antwort oder Recherche im Chat: dafuer gibt es keine Hooks. Bei einer Nachfrage
    # zeigt das Fenster "Antwort stoppen" ebenfalls, dann zaehlt es nicht als zweite Arbeit.
    if "wait" not in found and chat_working():
        found.add("work")
    if scripts_running(own):  # zaehlt nur, wenn kein Claude arbeitet
        found.add("script")
    if "wait" in found and "error" not in found:  # Nachfrage im Wechsel mit den anderen
        if "work" in found:
            return "w"
        if "script" in found:
            return "s"
        if "done" in found:
            return "d"
    return next((LETTER[s] for s in PRIORITY if s in found), "D")  # nichts los = Leerlauf


def open_port(name):
    import serial
    s = serial.Serial()
    s.port, s.baudrate, s.timeout, s.write_timeout = name, 115200, 0.2, 1
    s.dtr = s.rts = False  # kein Reset beim Oeffnen
    s.open()
    return s


def is_ours(s, seconds=2.5):
    """Version des Boards, 0 = ein anderes. Hoert nur zu und schreibt nichts.

    Version 1 versteht nur den Buchstaben, ab 2 auch die Zeile aus daten.py.
    """
    end, buf = time.time() + seconds, b""
    while time.time() < end:
        buf = (buf + s.read(64))[-400:]
        hit = re.search(rb"claude-status (\d+) ", buf)
        if hit:
            return int(hit.group(1))
    return 0


def find_board(fixed):
    import serial
    from serial.tools import list_ports
    ports = [fixed] if fixed else [
        p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x303A, 0x1001)]
    for name in ports:
        s = None
        try:
            s = open_port(name)
            version = is_ours(s)
            if version:
                return s, version
        except (serial.SerialException, OSError):
            pass
        if s:
            s.close()
    return None, 0


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--port")
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--daten", action="store_true",
                   help="im Protokoll die ganze Zeile zeigen, die ein Board ab Version 2 bekommt")
    a = a.parse_args()
    if sys.stdout is None:  # pythonw im Autostart: Protokoll, je Start neu
        sys.stdout = open(os.path.join(HERE, "claude_light.log"), "w", encoding="utf-8")
    board, version, shown, data = None, 0, None, None
    while True:
        if not a.dry_run and board is None:
            board, version = find_board(a.port)
            if board is None:
                time.sleep(10)
                continue
            print("Board an", board.port, "Version", version, flush=True)
        if data is None and (version >= 2 or a.daten):
            import daten  # erst hier: daten.py braucht dieses Modul
            data = daten.Collector()
        c = combined(viewed=open_session() if claude_in_view() else None)
        text = daten.line(c, data.snap) if data else c
        if (text if a.daten else c) != shown:
            shown = text if a.daten else c
            print(time.strftime("%H:%M:%S"), shown, flush=True)
        if board:
            try:
                board.write((text + "\n").encode() if version >= 2 else c.encode())
                board.reset_input_buffer()
            except OSError:  # auch SerialException: abgezogen
                board.close()
                board = None
        time.sleep(0.5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
