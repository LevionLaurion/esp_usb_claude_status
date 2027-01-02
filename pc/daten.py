"""Sammelt, was ein Display ausser der Farbe zeigen koennte. Liest nur.

  python daten.py           einmal ausgeben
  python daten.py --watch   alle 5 s neu, liest dann nur neue Zeilen

Quellen, alle nicht zugesichert und deshalb nur Ergaenzung:
  ~/.claude/sessions/*.json               laufende Sitzungen: Name, Status
  ~/.claude/projects/**/*.jsonl           Verbrauch je Antwort, Kosten je Sitzung
  state/<sitzung>.json                    Groesse des Kontextfensters (vom Hook)
  state/display.note                      Notiz einer Sitzung (von mcp_display.py)
  Claude-Data/*/claude-code-sessions      Modell und Effort je Sitzung (Desktop-App)
  claude -p /usage                        Plan-Limits, alle 5 min, kein Modellaufruf
  Claude-Data/*/plan-usage-history.json   Plan-Limits als Ersatz, wie die App sie zuletzt abfragte
Aus den Transkripten werden nur Zahlen, Modellnamen und Zeiten gelesen, keine Inhalte.

An ein Board ab Version 2 geht je Aenderung eine JSON-Zeile:
  s    Status wie bisher: W I D E 0 w d S s
  n    [offen, arbeiten, fragen]
  ses  bis zu vier Sitzungen, dringendste zuerst: [Status, Kontext in Prozent oder -1, Name]
  tok  Ausgabe-Tokens heute        wk7  je Tag der letzten 7 Tage, in Tausend
  wd   Wochentag von heute, 0 = Montag
  h5, wk, wm   Plan-Limits in Prozent: 5 Stunden, Woche, Woche des eigenen Modells
  h5r, wkr     Minuten bis zum Zuruecksetzen    age  Alter der Limits in Minuten
  msg, pro     Notiz einer Sitzung und ihr Fortschritt in Prozent
"""
import argparse, collections, datetime, glob, json, os, re, shutil, subprocess, threading, time

from claude_light import POLL_DIR, STATE_DIR, claude_status

PROJECTS = os.environ.get("CLAUDE_LIGHT_PROJECTS") or os.path.join(
    os.path.expanduser("~"), ".claude", "projects")
APP = os.environ.get("CLAUDE_LIGHT_APP") or os.path.join(
    os.environ.get("LOCALAPPDATA", ""), "Claude-Data", "*")
CLI = os.environ.get("CLAUDE_LIGHT_CLI") or shutil.which("claude") or os.path.join(
    os.path.expanduser("~"), ".local", "bin", "claude.exe")
CLI_EVERY = 300
# Mit einem API-Schluessel in der Umgebung rechnet die Kommandozeile ueber den ab und kennt
# keine Plan-Limits. Die uebrigen gibt eine Claude-Sitzung ihren Kindern mit.
NOT_FOR_CLI = re.compile(r"ANTHROPIC_|CLAUDECODE$|CLAUDE_CODE_|CLAUDE_AGENT_SDK_|CLAUDE_PID$")
DAYS = 7
WINDOW = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
TOKENS = WINDOW + ("output_tokens",)
LETTER = {"waiting": "I", "busy": "W", "idle": "D"}  # in dieser Reihenfolge dringend
WORD = {"I": "fragt", "W": "arbeitet", "D": "ruht"}
NOTE_MAX_AGE = 30 * 60
PLAN_MAX_AGE = 6 * 3600  # aelter ist fuer das 5-Stunden-Fenster wertlos


class Usage:
    """Verbrauch aus den Transkripten. Merkt sich je Datei, wie weit sie gelesen ist."""

    def __init__(self):
        self.offset = {}    # Datei -> gelesene Bytes
        self.counted = {}   # (Antwort, Anfrage) -> schon gezaehlte Tokens, sie kommt in Teilen
        self.days = collections.defaultdict(collections.Counter)  # Tag -> Summen
        self.context = {}   # Sitzung -> Tokens im Fenster bei der letzten Antwort
        self.cost = {}      # Sitzung -> Dollar laut letzter Abrechnung im Transkript
        self.active = collections.defaultdict(set)  # Tag -> Sitzungen

    def update(self):
        since = time.time() - DAYS * 86400
        for p in glob.glob(os.path.join(PROJECTS, "**", "*.jsonl"), recursive=True):
            try:
                if os.path.getmtime(p) < since or os.path.getsize(p) == self.offset.get(p):
                    continue
                with open(p, "rb") as f:
                    f.seek(self.offset.get(p, 0))
                    data = f.read()
            except OSError:
                continue
            end = data.rfind(b"\n") + 1  # eine halbe letzte Zeile kommt beim naechsten Mal
            self.offset[p] = self.offset.get(p, 0) + end
            for line in data[:end].splitlines():
                if b'"usage"' in line or b'"cost-state"' in line:
                    self.line(line)

    def line(self, raw):
        try:
            d = json.loads(raw)
            sid = d.get("sessionId")
            if d.get("type") == "cost-state":
                self.cost[sid] = float(d["totalCostUSD"])
                return
            m = d["message"]
            u = [int(m["usage"].get(k) or 0) for k in TOKENS]
            day = datetime.datetime.fromisoformat(
                d["timestamp"].replace("Z", "+00:00")).astimezone().date()
        except (ValueError, KeyError, TypeError, AttributeError):
            return
        key = (m.get("id"), d.get("requestId"))
        old = self.counted.get(key)
        self.counted[key] = u
        c = self.days[day]
        for k, new, before in zip(TOKENS, u, old or [0] * len(u)):
            c[k] += max(0, new - before)
        if old is None:
            c["answers"] += 1
            self.active[day].add(sid)
        if not d.get("isSidechain"):  # Subagenten haben ein eigenes Fenster
            self.context[sid] = sum(u[:len(WINDOW)])


def app_sessions():
    """{Sitzung: (Modell, Effort)} aus den Dateien der Desktop-App, nur kuerzlich benutzte."""
    out = {}
    for p in glob.glob(os.path.join(APP, "claude-code-sessions", "**", "local_*.json"),
                       recursive=True):
        try:
            if time.time() - os.path.getmtime(p) > 86400:
                continue
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
            out[d["cliSessionId"]] = (d.get("model") or "", d.get("effort") or "")
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def minutes_until(text, now):
    """'Jan 9, 7am' oder 'Jan 2, 5:40pm' in Ortszeit -> Minuten bis dahin, None = unlesbar."""
    base = datetime.datetime.fromtimestamp(now)
    for fmt in ("%Y %b %d, %I:%M%p", "%Y %b %d, %I%p"):
        try:
            t = datetime.datetime.strptime(f"{base.year} {text.strip()}", fmt)
        except ValueError:
            continue
        if t < base - datetime.timedelta(days=2):  # Jahreswechsel
            t = t.replace(year=base.year + 1)
        return max(0, int((t - base).total_seconds() // 60))
    return None


def parse_usage(text, now=None):
    """Plan-Limits aus dem Text von /usage. Leer, wenn keine drinstehen."""
    now, out = now or time.time(), {}
    for row in text.splitlines():
        m = re.match(r"\s*Current (session|week \(([^)]*)\)): (\d+)% used(?:.*resets ([^(]+))?", row)
        if not m:
            continue
        key = "h5" if m.group(1) == "session" else "wk" if m.group(2) == "all models" else "wm"
        if key in out:
            continue
        out[key] = int(m.group(3))
        left = minutes_until(m.group(4), now) if m.group(4) and key != "wm" else None
        if left is not None:
            out[key + "r"] = left
    return out


def cli_usage():
    """Plan-Limits ueber `claude -p /usage`: rund 6 s, kein Modellaufruf. Leer = geht nicht.

    Laeuft im eigenen Ordner und ohne gespeicherte Sitzung, damit die Abfrage weder als
    Sitzung zaehlt noch ein Transkript hinterlaesst.
    """
    env = {k: v for k, v in os.environ.items() if not NOT_FOR_CLI.match(k)}
    env["CLAUDE_LIGHT_STATE"] = POLL_DIR  # falls dabei ein Hook laeuft, schreibt er dorthin
    try:
        os.makedirs(POLL_DIR, exist_ok=True)
        p = subprocess.run([CLI, "-p", "/usage", "--no-session-persistence"], env=env,
                           cwd=POLL_DIR, stdin=subprocess.DEVNULL, capture_output=True, timeout=45,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return parse_usage(p.stdout.decode("utf-8", "replace"))
    except (OSError, subprocess.SubprocessError):
        return {}


def app_limits():
    """Letzter Messpunkt der Desktop-App als (Zeit, Limits). None = keiner."""
    best = None
    for p in glob.glob(os.path.join(APP, "plan-usage-history.json")):
        try:
            with open(p, encoding="utf-8") as f:
                s = json.load(f)["samples"][-1]
            if best is None or s["t"] > best["t"]:
                best = s
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            continue
    if best is None:
        return None
    return best["t"] / 1000, {"h5": best["u"].get("fh"), "wk": best["u"].get("sd")}


def plan_limits(cli=None, now=None):
    """Die frischere Quelle aus /usage und der Datei der App, mit Alter in s. None = keine."""
    found = [x for x in (cli, app_limits()) if x and x[1]]
    if not found:
        return None
    t, limits = max(found, key=lambda x: x[0])
    return dict(limits, age=(now or time.time()) - t, src="/usage" if (t, limits) == cli else "App")


def state_file(name):
    try:
        with open(os.path.join(STATE_DIR, name), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def snapshot(usage, now=None, cli=None):
    """Alles ausser dem Status, so wie es an das Board geht. cli = (Zeit, Limits aus /usage)."""
    now = now or time.time()
    today = datetime.datetime.fromtimestamp(now).date()
    rows = []
    for sid, (status, since, _, name) in claude_status().items():
        hook, used = state_file(sid + ".json"), usage.context.get(sid)
        window = hook.get("window")
        pct = min(100, round(100 * used / window)) if used and window else -1
        # Eine Schlussfrage kennt nur der Hook, Claude selbst meldet dann "idle".
        letter = "I" if hook.get("state") == "wait" else LETTER.get(status, "D")
        rows.append(("IWD".index(letter), -since, [letter, pct, (name or "")[:24]]))
    ses = [r[2] for r in sorted(rows)]
    week = [today - datetime.timedelta(days=i) for i in range(DAYS - 1, -1, -1)]
    snap = {"n": [len(ses), sum(s[0] == "W" for s in ses), sum(s[0] == "I" for s in ses)],
            "ses": ses[:4], "tok": usage.days[today]["output_tokens"],
            "wk7": [round(usage.days[d]["output_tokens"] / 1000) for d in week],
            "wd": today.weekday()}
    plan = plan_limits(cli, now)
    if plan and plan["age"] < PLAN_MAX_AGE:
        snap.update({k: v for k, v in plan.items() if k != "src"}, age=int(plan["age"] // 60))
    note = state_file("display.note")
    if note.get("text") and now - note.get("time", 0) < NOTE_MAX_AGE:
        snap["msg"] = str(note["text"])[:40]
        if isinstance(note.get("progress"), int):
            snap["pro"] = note["progress"]
    return snap


def line(letter, snap):
    """Die Zeile fuer das Board. Nur ASCII, Umlaute als \\u-Folge."""
    return json.dumps(dict(s=letter, **snap), separators=(",", ":"))


class Collector:
    """Haelt snap im Hintergrund aktuell, damit die Lampe nie auf die Dateien wartet."""

    def __init__(self, every=5):
        self.snap, self.every = {}, every
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        usage, cli, asked = Usage(), None, 0
        while True:
            try:
                usage.update()
                self.snap = snapshot(usage, cli=cli)
                if time.time() - asked > CLI_EVERY:
                    asked = time.time()
                    limits = cli_usage()
                    if limits:  # sonst bleibt der alte Stand, bis er zu alt ist
                        cli = (asked, limits)
                        self.snap = snapshot(usage, cli=cli)
            except Exception as e:  # Zusatzanzeige, darf die Lampe nie anhalten
                print("daten:", type(e).__name__, e, flush=True)
            time.sleep(self.every)


def span(seconds):
    m = int(seconds // 60)
    return f"{m} min" if m < 120 else f"{m // 60} h" if m < 48 * 60 else f"{m // 1440} Tage"


def report(usage, cli=None):
    now, today = time.time(), datetime.date.today()
    live, app, snap = claude_status(), app_sessions(), snapshot(usage, cli=cli)
    n = snap["n"]
    out = [f"Sitzungen  {n[0]} offen: {n[1]} arbeiten, {n[2]} fragen"]
    for sid, (status, since, _, name) in sorted(live.items(), key=lambda x: -x[1][1]):
        model, effort = app.get(sid, ("", ""))
        window, used = state_file(sid + ".json").get("window"), usage.context.get(sid)
        ctx = "-" if not used else f"{used / 1000:.0f}k" + (
            f" {100 * used / window:.0f} %" if window else "")
        cost = f"{usage.cost[sid]:.2f} $" if sid in usage.cost else "-"
        out.append(f"  {WORD.get(LETTER.get(status), status):9} seit {span(now - since):8} "
                   f"{model.replace('claude-', ''):11} {effort:6} Kontext {ctx:>10}  {cost:>9}  "
                   f"{(name or '')[:40]}")
    c = usage.days[today]
    out.append(f"Heute      {c['output_tokens'] / 1e6:.2f} Mio. Ausgabe-Tokens, {c['answers']} "
               f"Antworten, {len(usage.active[today])} Sitzungen")
    out.append("7 Tage     " + " ".join(f"{k / 1000:.1f}" for k in snap["wk7"])
               + " Mio. Ausgabe-Tokens")
    plan = plan_limits(cli, now)
    if plan:
        show = lambda k, r: ("-" if plan.get(k) is None else f"{plan[k]} %") + (
            f" (neu in {span(plan[r] * 60)})" if plan.get(r) is not None else "")
        out.append(f"Plan       5 Stunden {show('h5', 'h5r')}, Woche {show('wk', 'wkr')}"
                   + (f", Woche Modell {plan['wm']} %" if "wm" in plan else ""))
        out.append(f"           Quelle {plan['src']}, Stand vor {span(plan['age'])}"
                   + (", zu alt fuer das Board" if plan["age"] >= PLAN_MAX_AGE else ""))
    else:
        out.append("Plan       keine Limits gefunden")
    if "msg" in snap:
        out.append(f"Notiz      {snap['msg']}" + (f" ({snap['pro']} %)" if "pro" in snap else ""))
    text = line("?", snap)
    return "\n".join(out + [f"Zeile      {len(text)} Zeichen: {text}"])


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--watch", action="store_true")
    a = a.parse_args()
    usage, cli = Usage(), None
    while True:
        t = time.time()
        if cli is None or t - cli[0] > CLI_EVERY:
            cli = (t, cli_usage())
        usage.update()
        print(report(usage, cli))
        print(f"({time.time() - t:.1f} s)\n", flush=True)
        if not a.watch:
            break
        time.sleep(5)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
