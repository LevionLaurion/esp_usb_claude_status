"""Hat der Benutzer Claude gerade vor sich? Nur Windows, liest keine Inhalte.

python anwesenheit.py  zeigt die Werte einmal an
"""
import ctypes, os
from ctypes import wintypes as w

IDLE_S = 120  # so lange ohne Maus und Tastatur gilt als "nicht am Platz"
u32 = ctypes.WinDLL("user32")
k32 = ctypes.WinDLL("kernel32")
u32.GetForegroundWindow.restype = w.HWND
u32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k32.OpenProcess.restype = w.HANDLE
k32.CloseHandle.argtypes = [w.HANDLE]
k32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
k32.GetTickCount.restype = w.DWORD


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.UINT), ("dwTime", w.DWORD)]


def process_name(pid):
    """Programmname zu einer Prozessnummer, leer wenn es ihn nicht (mehr) gibt."""
    h = k32.OpenProcess(0x1000, False, pid)  # nur Basisdaten
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        return os.path.basename(buf.value).lower() if ok else ""
    finally:
        k32.CloseHandle(h)


def foreground_exe():
    """Programm im Vordergrund. Bei gesperrtem PC leer oder lockapp.exe."""
    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = w.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return process_name(pid.value)


def idle_seconds():
    i = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not u32.GetLastInputInfo(ctypes.byref(i)):
        return 0
    return ((k32.GetTickCount() - i.dwTime) & 0xFFFFFFFF) / 1000


def claude_in_view(exe=None, idle=None):
    exe = foreground_exe() if exe is None else exe
    idle = idle_seconds() if idle is None else idle
    return exe == "claude.exe" and idle < IDLE_S


if __name__ == "__main__":
    print(foreground_exe() or "(gesperrt/unbekannt)", f"{idle_seconds():.0f} s ohne Eingabe", "->",
          "LED aus" if claude_in_view() else "LED an")
