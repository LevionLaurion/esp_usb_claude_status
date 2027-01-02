"""Experiment: MCP-Server, mit dem eine Claude-Sitzung eine Zeile aufs Display schreibt.

Spricht MCP ueber Standardein- und -ausgabe, ohne Zusatzbibliothek. Schreibt nur die
Notiz nach state/display.note, den seriellen Anschluss haelt allein claude_light.py.
Eintrag in .mcp.json:  {"mcpServers": {"display": {"command": "python", "args": ["pc/mcp_display.py"]}}}
"""
import json, os, re, sys, time

STATE_DIR = os.environ.get("CLAUDE_LIGHT_STATE") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "state")
NOTE = os.path.join(STATE_DIR, "display.note")
TOOL = {
    "name": "display_note",
    "description": "Show one short line on the user's desk display, e.g. 'Tests 42/42' or "
                   "'Build 3 of 7'. It stays for 30 minutes or until replaced. An empty text "
                   "clears it. At most 40 characters are shown.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "The line to show. No secrets."},
            "progress": {"type": "integer", "minimum": 0, "maximum": 100,
                         "description": "Optional progress bar in percent."},
        },
        "required": ["text"],
    },
}
HELP = ("A small display on the user's desk. Use display_note sparingly: for a milestone of a "
        "long task or what a long wait is for. Never for secrets or file contents.")


def set_note(args):
    text = re.sub(r"\s+", " ", str(args.get("text") or "")).strip()[:40]
    if not text:
        if os.path.exists(NOTE):
            os.remove(NOTE)
        return "cleared"
    note = {"text": text, "time": time.time()}
    if isinstance(args.get("progress"), int):
        note["progress"] = max(0, min(100, args["progress"]))
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = f"{NOTE}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(note, f)
    os.replace(tmp, NOTE)
    return "shown: " + text


def answer(msg):
    """Antwort auf eine Anfrage, None bei einer blossen Mitteilung."""
    method, params = msg.get("method"), msg.get("params") or {}
    if "id" not in msg:
        return None
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "claude-status-display", "version": "0.1"},
                  "instructions": HELP}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [TOOL]}
    elif method == "tools/call" and params.get("name") == TOOL["name"]:
        try:
            result = {"content": [{"type": "text", "text": set_note(params.get("arguments") or {})}]}
        except OSError as e:
            result = {"content": [{"type": "text", "text": f"not shown: {e}"}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": msg["id"],
                "error": {"code": -32601, "message": f"unknown: {method}"}}
    return {"jsonrpc": "2.0", "id": msg["id"], "result": result}


def main():
    for raw in sys.stdin.buffer:
        try:
            reply = answer(json.loads(raw.decode("utf-8")))
        except (ValueError, AttributeError):
            continue
        if reply:
            sys.stdout.buffer.write(json.dumps(reply).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
