"""Claude-Code-Hook: merkt sich den Status je Sitzung in state/<session>.json.

Laufende Subagenten bekommen je eine leere Datei <session>--<agent>.agent.

Speichert nur Status, Ereignisname und Zeit, keine Inhalte. Gibt nichts aus und
endet immer mit 0, damit Claude nie davon aufgehalten wird.
"""
import glob, json, os, re, sys, time

STATE_DIR = os.environ.get("CLAUDE_LIGHT_STATE") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "state")
WAIT_NOTES = {"permission_prompt", "elicitation_dialog", "elicitation_url_dialog",
              "agent_needs_input"}
WAIT_TOOLS = {"AskUserQuestion", "ExitPlanMode"}
WRAP_UP = "mcp__ccd_turn__wrap_up"  # Kasten "naechster Schritt" der Desktop-App
TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PostToolUseFailure"}


# Hintergrundaufgaben, die als "arbeitet" zaehlen. Shells nicht: ein
# Entwicklungsserver laeuft ewig, ohne dass Claude arbeitet.
HAND_BACK = "SubagentHandback"  # Subagent gibt sein Ergebnis ab, danach ist Schluss
AGENT_TASKS = {"subagent", "workflow", "teammate"}


def clean(text):
    return re.sub(r"[^A-Za-z0-9_-]", "", str(text or ""))[:80]


def track_agents(ev, sid):
    """Haelt die Markierungen der laufenden Subagenten aktuell."""
    name, agent = ev.get("hook_event_name"), clean(ev.get("agent_id"))
    prefix = os.path.join(STATE_DIR, sid + "--")
    keep, drop = set(), set()
    if name == "SessionEnd":
        drop = set(glob.glob(prefix + "*.agent"))
    elif name == "Stop" and isinstance(ev.get("background_tasks"), list):
        keep = {prefix + clean(t.get("id")) + ".agent" for t in ev["background_tasks"]
                if t.get("type") in AGENT_TASKS}
        drop = set(glob.glob(prefix + "*.agent")) - keep
    elif agent and (name in ("SubagentStop", "PermissionRequest")
                    or ev.get("tool_name") == HAND_BACK):
        drop = {prefix + agent + ".agent"}  # fertig oder wartet selbst
    elif agent and (name == "SubagentStart" or name in TOOL_EVENTS):
        keep = {prefix + agent + ".agent"}
    for p in keep:
        with open(p, "w"):
            pass
        os.utime(p)
    for p in drop:
        try:
            os.remove(p)
        except OSError:
            pass


def ends_with_question(text):
    return str(text or "").rstrip(" \t\r\n*_`)\"'").endswith("?")


def next_state(ev, old):
    """Neuer Eintrag, None = nichts aendern, 'remove' = Sitzung vergessen."""
    name = ev.get("hook_event_name")
    agent = ev.get("agent_id") or ""
    if name == "SessionEnd":
        return "remove"
    if name == "PermissionRequest" or (
            name == "Notification" and ev.get("notification_type") in WAIT_NOTES):
        if old.get("state") == "wait":
            return None
        return {"state": "wait", "by": agent, "before": old.get("state", "work")}
    if agent:  # Subagenten beenden nur ihr eigenes Warten
        if name in TOOL_EVENTS and old.get("state") == "wait" and old.get("by") == agent:
            return {"state": old.get("before", "work")}
        return None
    if name == "PreToolUse" and ev.get("tool_name") in WAIT_TOOLS:
        return {"state": "wait", "by": "", "before": "work"}
    if name == "UserPromptSubmit":
        return {"state": "work", "ask": False}
    if name == "PreToolUse" and ev.get("tool_name") == WRAP_UP:
        return {"state": "work", "ask": bool((ev.get("tool_input") or {}).get("ask"))}
    if name in TOOL_EVENTS:
        return {"state": "work"}
    if name == "Stop" and (old.get("ask") or ends_with_question(ev.get("last_assistant_message"))):
        return {"state": "wait", "by": "", "before": "done"}
    if name in ("Stop", "Interrupt"):
        return {"state": "done"}
    if name == "StopFailure":
        return {"state": "error"}
    return None


def main():
    ev = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sid = clean(ev.get("session_id"))
    if not sid:
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    track_agents(ev, sid)
    if os.path.exists(os.path.join(STATE_DIR, "debug.log")):  # nur zur Fehlersuche
        with open(os.path.join(STATE_DIR, "debug.log"), "a", encoding="utf-8") as f:
            f.write(f"{time.time():.2f} {sid[:4]} {clean(ev.get('agent_id'))[:4]:4} "
                    f"{ev.get('hook_event_name')} {ev.get('tool_name', '')}\n")
    path = os.path.join(STATE_DIR, sid + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {}
    new = next_state(ev, old)
    if new is None:
        return
    if new == "remove":
        if os.path.exists(path):
            os.remove(path)
        return
    new.setdefault("ask", old.get("ask", False))  # gilt bis zur naechsten Nachricht
    new.update(event=ev.get("hook_event_name"), time=time.time())
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(new, f)
    for _ in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: das PC-Programm liest gerade
            time.sleep(0.01)
    os.remove(tmp)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
