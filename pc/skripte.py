"""Laufen noch Skripte, die eine Claude-Sitzung gestartet hat? Nur Windows.

Claude startet jeden Befehl als Shell direkt unter dem Prozess der Sitzung.
Server, die auf einem Port lauschen, zaehlen nicht: die laufen dauerhaft.

python skripte.py  zeigt die gefundenen Shells einmal an
"""
import ctypes, struct, time
from ctypes import wintypes as w

SHELLS = {"bash.exe", "sh.exe", "pwsh.exe", "powershell.exe"}
MIN_AGE = 3  # juengere sind meist Hooks oder kurze Befehle
MAX_AGE = 6 * 3600  # vergessene Endlosschleifen nicht ewig anzeigen
START_S = 60  # was gleich beim Sitzungsstart kommt, sind Zusatzserver (MCP)
k32 = ctypes.WinDLL("kernel32")
iph = ctypes.WinDLL("iphlpapi")


class ENTRY(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("pid", w.DWORD),
                ("heap", ctypes.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                ("parent", w.DWORD), ("prio", w.LONG), ("flags", w.DWORD), ("exe", w.WCHAR * 260)]


k32.CreateToolhelp32Snapshot.restype = w.HANDLE
k32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
k32.Process32FirstW.argtypes = k32.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(ENTRY)]
k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k32.OpenProcess.restype = w.HANDLE
k32.CloseHandle.argtypes = [w.HANDLE]
k32.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4


def processes():
    """{Elternprozess: [(pid, exe)]}"""
    out, e = {}, ENTRY()
    e.dwSize = ctypes.sizeof(ENTRY)
    snap = k32.CreateToolhelp32Snapshot(2, 0)
    if snap in (None, w.HANDLE(-1).value):
        return out
    try:
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out.setdefault(e.parent, []).append((e.pid, e.exe.lower()))
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return out


def started(pid):
    """Startzeit als Unixzeit, None wenn nicht lesbar."""
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        t = [w.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(h, *map(ctypes.byref, t)):
            return None
        return ((t[0].dwHighDateTime << 32) + t[0].dwLowDateTime) / 1e7 - 11644473600
    finally:
        k32.CloseHandle(h)


def listeners():
    """Prozesse, die auf einem TCP-Port lauschen."""
    pids = set()
    for family, row, at in ((2, 24, 20), (23, 56, 52)):  # IPv4, IPv6: Zeilenlaenge, Lage der pid
        size = w.DWORD(0)
        iph.GetExtendedTcpTable(None, ctypes.byref(size), False, family, 3, 0)
        size.value += 4096
        buf = ctypes.create_string_buffer(size.value)
        if iph.GetExtendedTcpTable(buf, ctypes.byref(size), False, family, 3, 0) == 0:
            for i in range(struct.unpack_from("<I", buf)[0]):
                pids.add(struct.unpack_from("<I", buf, 4 + i * row + at)[0])
    return pids


def tree(children, pid):
    out, todo = set(), [pid]
    while todo:
        p = todo.pop()
        if p not in out:
            out.add(p)
            todo += [c for c, _ in children.get(p, [])]
    return out


def running_scripts(session_pid, children=None, ports=None, now=None):
    """Shells dieser Sitzung, die als laufende Arbeit zaehlen."""
    children = processes() if children is None else children
    now, found = now or time.time(), []
    begin = started(session_pid)
    if begin is None:
        return found
    for pid, exe in children.get(session_pid, []):
        t = started(pid) if exe in SHELLS else None
        if t is None or t < begin + START_S or not MIN_AGE <= now - t < MAX_AGE:
            continue
        ports = listeners() if ports is None else ports
        if not tree(children, pid) & ports:
            found.append(pid)
    return found


if __name__ == "__main__":
    from claude_light import claude_status
    for sid, (status, _, pid, _) in claude_status().items():
        print(sid[:8], status, "Skripte:", running_scripts(pid) or "keine")
