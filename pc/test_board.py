"""python test_board.py : schickt jeden Status ans Board und prueft die Antwort."""
import time
import claude_light as cl

s, version = cl.find_board(None)
assert s, "Board nicht gefunden"
print("Board an", s.port, "Version", version)
for c, name in [("W", "arbeitet"), ("I", "wartet"), ("D", "fertig"), ("E", "Fehler"), ("w", "wartet, andere arbeiten"), ("d", "wartet, andere fertig"), ("S", "nur Skript"), ("s", "wartet, Skript laeuft"), ("0", "aus")]:
    buf, end = b"", time.time() + 2.5
    while time.time() < end:
        s.write(c.encode())
        buf += s.read(64)
        time.sleep(0.3)
    lines = [x for x in buf.split(b"\n") if x.startswith(b"claude-status 1 ")]
    assert lines and lines[-1].strip().endswith(c.encode()), (c, buf)
    print("ok", c, name)
s.write(b"W"); time.sleep(12); s.reset_input_buffer()
buf, end = b"", time.time() + 3
while time.time() < end: buf += s.read(64)
assert b"claude-status 1 X" in buf, buf
print("ok X kein Dienst ohne PC")
s.close()
