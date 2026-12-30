"""Laeuft in der Desktop-App gerade eine Antwort oder Recherche im Chat? Nur Windows.

Fuer den Chat gibt es weder Hooks noch eine Statusdatei. Solange Claude dort
arbeitet, zeigt das Fenster aber die Schaltflaeche "Antwort stoppen". Gefragt wird
ueber die Bedienungshilfen (UI Automation) nur nach dieser Schaltflaeche, Inhalte
werden nicht gelesen. Gilt nur fuer die Unterhaltung, die im Fenster offen ist.

python chat.py  zeigt den Wert einmal an
"""
import ctypes, threading, time
from ctypes import POINTER, byref, c_void_p, wintypes as w

from anwesenheit import process_name

STOP_NAMES = ("Antwort stoppen", "Stop response")  # je nach Sprache der App
EVERY_S = 3
MISSES = 2     # so oft muss die Schaltflaeche fehlen, bevor "fertig" gilt
STALE_S = 15   # haengt die Abfrage, gilt der letzte Wert nicht mehr
NAME, CONTROL_TYPE, BUTTON, DESCENDANTS = 30005, 30003, 50000, 4
u32 = ctypes.WinDLL("user32")
ole32 = ctypes.WinDLL("ole32")
oleaut32 = ctypes.WinDLL("oleaut32")
ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
u32.EnumWindows.argtypes = [ENUM, w.LPARAM]
u32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u32.GetWindowTextLengthW.argtypes = [w.HWND]
u32.GetWindowThreadProcessId.argtypes = [w.HWND, POINTER(w.DWORD)]
oleaut32.SysAllocString.argtypes = [w.LPCWSTR]
oleaut32.SysAllocString.restype = c_void_p


class GUID(ctypes.Structure):
    _fields_ = [("a", w.DWORD), ("b", w.WORD), ("c", w.WORD), ("d", ctypes.c_ubyte * 8)]


class VARIANT(ctypes.Structure):
    _fields_ = [("vt", w.WORD), ("r1", w.WORD), ("r2", w.WORD), ("r3", w.WORD),
                ("value", c_void_p), ("pad", c_void_p)]


def guid(text):
    g = GUID()
    ole32.CLSIDFromString(ctypes.c_wchar_p(text), byref(g))
    return g


def call(obj, index, types, *args):
    """Methode Nr. index einer COM-Schnittstelle. Wirft OSError bei Fehler."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    hr = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *types)(table[index])(obj, *args)
    if hr < 0:
        raise OSError(f"COM-Fehler {hr & 0xFFFFFFFF:#x}")


def automation():
    """(IUIAutomation, Bedingung 'Schaltflaeche mit einem der Namen')."""
    uia, out = c_void_p(), c_void_p
    hr = ole32.CoCreateInstance(byref(guid("{ff48dba4-60ef-4201-aa87-54103eef594e}")), None, 1,
                                byref(guid("{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}")), byref(uia))
    if hr < 0 or not uia:
        raise OSError("UI Automation fehlt")

    def prop(pid, vt, value):  # CreatePropertyCondition
        cond = out()
        call(uia, 23, (ctypes.c_int, VARIANT, POINTER(c_void_p)), pid, VARIANT(vt=vt, value=value), byref(cond))
        return cond

    def join(index, a, b):  # 25 CreateAndCondition, 28 CreateOrCondition
        cond = out()
        call(uia, index, (c_void_p, c_void_p, POINTER(c_void_p)), a, b, byref(cond))
        return cond

    names = [prop(NAME, 8, oleaut32.SysAllocString(n)) for n in STOP_NAMES]
    return uia, join(25, prop(CONTROL_TYPE, 3, BUTTON), join(28, *names))


def claude_windows():
    """Fenster der Desktop-App (Electron), auch minimierte."""
    found = []

    def each(hwnd, _):
        cls, pid = ctypes.create_unicode_buffer(64), w.DWORD()
        u32.GetClassNameW(hwnd, cls, 64)
        if cls.value == "Chrome_WidgetWin_1" and u32.GetWindowTextLengthW(hwnd):
            u32.GetWindowThreadProcessId(hwnd, byref(pid))
            if process_name(pid.value) == "claude.exe":
                found.append(hwnd)
        return True

    u32.EnumWindows(ENUM(each), 0)
    return found


def stop_button(uia, cond, hwnd):
    el, hit = c_void_p(), c_void_p()
    call(uia, 6, (w.HWND, POINTER(c_void_p)), hwnd, byref(el))  # ElementFromHandle
    try:
        call(el, 5, (ctypes.c_int, c_void_p, POINTER(c_void_p)), DESCENDANTS, cond, byref(hit))  # FindFirst
    finally:
        call(el, 2, ())  # Release
    if hit:
        call(hit, 2, ())
    return bool(hit)


def look(session=None):
    """Einmal nachsehen. session = (uia, cond) spart das Anlegen."""
    uia, cond = session or automation()
    hit = False
    for hwnd in claude_windows():
        try:
            hit = hit or stop_button(uia, cond, hwnd)
        except OSError:  # Fenster gerade geschlossen
            pass
    return hit


_seen = (0.0, False)  # (wann zuletzt gefragt, Ergebnis)
_thread = None


def _watch():
    global _seen
    ole32.CoInitializeEx(None, 0)
    session, misses = None, MISSES
    while True:
        try:
            session = session or automation()
            misses = 0 if look(session) else misses + 1
            _seen = (time.monotonic(), misses < MISSES)
        except Exception:  # Zusatzanzeige, darf die Lampe nie anhalten
            session = None
        time.sleep(EVERY_S)


def chat_working():
    """Fragt im Hintergrund alle 3 s, damit ein haengendes Fenster die Lampe nicht aufhaelt."""
    global _thread
    if _thread is None:
        _thread = threading.Thread(target=_watch, daemon=True)
        _thread.start()
    when, hit = _seen
    return hit and time.monotonic() - when < STALE_S


if __name__ == "__main__":
    ole32.CoInitializeEx(None, 0)
    s = automation()
    look(s)          # die erste Frage schaltet die Bedienungshilfen der App erst ein
    time.sleep(2)
    print(len(claude_windows()), "Fenster ->", "Claude arbeitet im Chat" if look(s) else "keine laufende Antwort")
