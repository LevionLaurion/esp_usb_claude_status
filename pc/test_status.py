"""python test_status.py : prueft Hook und Zusammenfassung ohne Board."""
import json, os, subprocess, sys, tempfile, time

tmp = tempfile.mkdtemp()
os.environ["CLAUDE_LIGHT_STATE"] = tmp
os.environ["CLAUDE_LIGHT_SESSIONS"] = own = tempfile.mkdtemp()
import claude_light as cl
cl.chat_working = lambda: False  # das echte Claude-Fenster soll die Pruefung nicht stoeren
HOOK =os.path.join(os.path.dirname(os.path.abspath(__file__)), "hook.py")


def send(event, sid="a", **kw):
    r = subprocess.run([sys.executable, "-S", HOOK], capture_output=True,
                       input=json.dumps(dict(hook_event_name=event, session_id=sid, **kw)).encode())
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b""), r


def check(want, what):
    got = cl.combined()
    assert got == want, f"{what}: {got} statt {want}"
    print("ok", want, what)


check("D", "keine Sitzung")
send("UserPromptSubmit"); check("W", "Prompt gesendet")
send("PermissionRequest", tool_name="Bash"); check("I", "Freigabe noetig")
send("PostToolUse", tool_name="Bash"); check("W", "freigegeben")
send("PreToolUse", tool_name="AskUserQuestion"); check("I", "Rueckfrage")
send("PostToolUse", tool_name="AskUserQuestion"); check("W", "beantwortet")
send("Stop"); check("D", "fertig")
send("Notification", notification_type="idle_prompt"); check("D", "Leerlauf bleibt fertig")
send("SubagentStart", agent_id="x"); check("W", "Subagent laeuft nach dem Ende weiter")
send("PreToolUse", agent_id="x", tool_name="Read"); check("W", "Subagent arbeitet")
send("PermissionRequest", agent_id="x"); check("I", "Subagent braucht Freigabe")
send("PostToolUse", agent_id="y"); check("w", "anderer Subagent arbeitet weiter")
send("SubagentStop", agent_id="y"); check("I", "der ist fertig")
send("PostToolUse", agent_id="x"); check("W", "Freigabe erteilt")
send("SubagentStop", agent_id="x"); check("D", "Subagent fertig")
send("PreToolUse", agent_id="q", tool_name="Read"); send("PostToolUse", agent_id="q", tool_name="SubagentHandback"); check("D", "Subagent hat abgegeben")
T = [{"id": "z", "type": "subagent"}, {"id": "s", "type": "shell"}]
send("Stop", background_tasks=T); check("W", "Liste nennt laufenden Subagenten")
assert cl.combined(time.time() + 40 * 60) == "W"; print("ok W Subagent 40 min ohne Lebenszeichen")
send("Stop", background_tasks=T, last_assistant_message="Weiter?"); check("w", "Frage, Subagent laeuft")
send("Stop", background_tasks=T[1:]); check("D", "nur noch eine Shell")
WU = "mcp__ccd_turn__wrap_up"
send("UserPromptSubmit"); send("PreToolUse", tool_name=WU, tool_input={"recap": "r", "ask": "Weiter?"})
send("PostToolUse", tool_name=WU); check("W", "Frage gestellt, Antwort laeuft noch")
send("Stop"); check("I", "Antwort endet mit Frage im Kasten")
send("UserPromptSubmit"); check("W", "Frage beantwortet")
send("PreToolUse", tool_name=WU, tool_input={"recap": "r"}); send("Stop", last_assistant_message="Erledigt."); check("D", "ohne Frage")
send("Stop", last_assistant_message="Soll ich **weitermachen?**"); check("I", "Frage im Text")
send("UserPromptSubmit"); send("Stop"); check("D", "wieder fertig")
ARCHIVE = {"recap": "r", "ask": "Archivieren?", "actions": [{"action": "archive"}]}
send("UserPromptSubmit"); send("PreToolUse", tool_name=WU, tool_input=ARCHIVE)
send("Stop", last_assistant_message="Soll ich diese Sitzung archivieren?"); check("D", "Angebot zu archivieren ist keine Frage")
send("Stop", last_assistant_message="Weiter?"); check("D", "das gilt bis zur naechsten Nachricht")
send("UserPromptSubmit"); send("Stop", last_assistant_message="Weiter?"); check("I", "danach zaehlt eine Frage wieder")
send("PreToolUse", tool_name=WU, tool_input=dict(ARCHIVE, actions=ARCHIVE["actions"] + [{"label": "Nein"}]))
send("Stop"); check("I", "Archivieren neben einer Antwort ist eine Frage")
send("PreToolUse", tool_name=WU, tool_input=dict(ARCHIVE, actions="archive")); send("Stop"); check("I", "Knoepfe nicht lesbar")
send("UserPromptSubmit"); send("Stop"); check("D", "und wieder fertig")
send("UserPromptSubmit", sid="b"); check("W", "zweite Sitzung arbeitet")
send("PermissionRequest"); check("w", "Nachfrage, andere arbeitet")
send("Stop", sid="b"); check("d", "Nachfrage, andere fertig")
send("PermissionRequest", sid="b"); check("I", "beide warten")
send("UserPromptSubmit", sid="b"); send("PostToolUse"); check("W", "Nachfrage beantwortet")
send("StopFailure"); check("E", "Fehler gewinnt")
send("SessionEnd"); check("W", "erste Sitzung beendet")
send("Interrupt", sid="b"); check("D", "abgebrochen")
assert cl.combined(time.time() + 16 * 60) == "D"; print("ok D veraltet")


def claude(status, sid="c", ago=0, name=None):
    with open(os.path.join(own, sid + ".json"), "w") as f:
        json.dump(dict(pid=1, sessionId=sid, status=status, name=name,
                       statusUpdatedAt=(time.time() - ago) * 1000), f)


cl.process_name = lambda pid: "claude.exe"
real_scripts = cl.scripts_running
cl.scripts_running = lambda own: True
send("Stop", sid="s"); check("S", "Skript laeuft, Claude fertig")
send("UserPromptSubmit", sid="s"); check("W", "Claude arbeitet, Skript nebenher")
send("Stop", sid="s", last_assistant_message="Weiter?"); check("s", "Skript laeuft, Frage offen")
send("SessionEnd", sid="s"); cl.scripts_running = real_scripts
send("SessionEnd", sid="b")


def talk(*origins):  # Transkript: Claude Code nennt je Nachricht die Herkunft
    path = os.path.join(tmp, "t.jsonl")
    with open(path, "w") as f:
        f.write('{"type":"mode"}\n')
        f.writelines('{"type":"user","turnOrigin":"%s"}\n' % o for o in origins)
    return dict(transcript_path=path, last_assistant_message="Weiter?")


send("Stop", sid="k", **talk("host_synthetic", "peer")); check("D", "Frage einer von Claude gestarteten Sitzung")
send("PermissionRequest", sid="k"); check("I", "deren Freigabe bleibt orange")
send("PostToolUse", sid="k")
send("Stop", sid="k", **talk("host_synthetic", "human")); check("I", "dort hat der Benutzer selbst geschrieben")
send("Stop", sid="k", **talk("peer")); check("D", "nur eine andere Sitzung hat geschrieben")
send("Stop", sid="k", **talk()); check("I", "Transkript nennt keine Herkunft")
send("Stop", sid="k", **talk("peer")); send("Stop", sid="k", **dict(talk(), transcript_path=tmp)); check("I", "Transkript nicht lesbar")
send("SessionEnd", sid="k")
claude("busy"); check("W", "Claude meldet busy, kein Hook")
claude("waiting"); check("I", "Claude meldet waiting, kein Hook")
send("Stop", sid="c"); claude("busy"); check("W", "Hook fertig, Claude noch busy")
send("Stop", sid="c", last_assistant_message="Weiter?"); check("w", "Frage offen, Claude busy")
claude("idle"); check("I", "Frage offen, Claude idle")
send("PermissionRequest", sid="c"); send("UserPromptSubmit", sid="c"); send("PermissionRequest", sid="c")
claude("busy"); check("I", "Freigabe bleibt orange")
send("UserPromptSubmit", sid="c"); claude("idle", ago=60); check("W", "alter idle-Eintrag zaehlt nicht")
claude("idle", ago=-1); check("D", "Ende verpasst")
claude("busy"); assert cl.combined(time.time() + 5 * 3600) == "W"; print("ok W busy laeuft nicht ab")
cl.process_name = lambda pid: ""; send("SessionEnd", sid="c"); check("D", "Prozess weg")
cl.chat_working = lambda: True; check("W", "Recherche im Chat, keine Sitzung")
send("PermissionRequest", sid="e"); check("I", "Nachfrage bleibt orange, Fenster zeigt Stopp")
send("PostToolUse", sid="e"); send("Stop", sid="e"); check("W", "Sitzung fertig, Chat arbeitet noch")
cl.chat_working = lambda: False; check("D", "Recherche fertig")
send("SessionEnd", sid="e")


def view(want, viewed, what):  # Claude-Fenster vorn, Sitzung "viewed" ist offen
    got = cl.combined(viewed=viewed)
    assert got == want, f"{what}: {got} statt {want}"
    print("ok", want, "im Blick:", what)


cl.process_name = lambda pid: "claude.exe"
claude("waiting", sid="v", name="Alpha"); send("PermissionRequest", sid="v")
view("0", "Alpha", "die offene Sitzung fragt")
view("I", "Beta", "eine andere Sitzung fragt")
view("I", "Claude", "keine Sitzung offen, eine fragt")
send("PostToolUse", sid="v"); claude("busy", sid="v", name="Alpha")
view("0", "Beta", "andere arbeitet nur")
send("Stop", sid="h", last_assistant_message="Weiter?")
view("I", "Alpha", "Frage ohne Sitzungsdatei")
send("SessionEnd", sid="h"); send("SessionEnd", sid="v"); os.remove(os.path.join(own, "v.json"))
cl.process_name = lambda pid: ""
check("D", "nach den Blick-Pruefungen wieder Leerlauf")
subprocess.run([sys.executable, "-S", HOOK], input=b"kaputt", check=True)
from anwesenheit import claude_in_view as v, session_name
assert session_name("Alpha \u2013 Claude") == "Alpha" and session_name("Was? - Claude") == "Was?", "Titel"
assert session_name("Claude") == "Claude" and session_name("Mein Claude") == "Mein Claude", "Titel ohne Sitzung"
assert v("claude.exe", 5) and not v("claude.exe", 200), "Leerlaufzeit"
assert not v("chrome.exe", 5) and not v("lockapp.exe", 5) and not v("", 5), "Vordergrund"
print("ok Anwesenheit")
t = time.time()
for _ in range(10): send("PreToolUse")
print(f"Hook im Mittel {(time.time() - t) * 100:.0f} ms")
