"""Die Anzeige am PC: ein Kreis im Infobereich als LED, ein Klick darauf zeigt das Display.

  pythonw anzeige.py                      starten, ohne Konsolenfenster
  python anzeige.py --abspielen DATEI     eine Aufnahme ansehen, --tempo 30 = 30-fach

Der Kreis pulsiert und wechselt die Farbe wie die LED am Board. Klick auf den Kreis: Display
zeigen oder verstecken. Klick ins Display: naechste Seite, wie die Taste am Board. Rechtsklick
ins Display: Groesse, zuerst so viele Pixel wie das Original. Rechtsklick auf den Kreis: beenden.

Die Seiten sind firmware/src/tdongle.cpp nachgebaut, Zeile fuer Zeile mit denselben
Koordinaten. Massgeblich ist die Firmware: wer dort etwas aendert, aendert es hier. Die
Schrift kommt aus der Bibliothek, mit der die Firmware gebaut wird (einmal bauen genuegt).

Nebenbei wird aufgenommen, was ein Board bekaeme: state/aufnahme/<Tag>.jsonl, je Zeile die
Zeit und die Zeile aus daten.py. Darin stehen Sitzungsnamen und Notizen.
"""
import argparse, ctypes, glob, json, math, os, queue, re, threading, time
from ctypes import wintypes as w

HERE = os.path.dirname(os.path.abspath(__file__))
W, H, ZOOMS = 160, 80, (1, 2, 3, 4)
PC_TIMEOUT, PAGE_BACK, RECORD_EVERY = 10, 30, 30
LEVELS = 16  # Helligkeitsstufen des Kreises im Infobereich


def rgb(c):
    """Auf die 65536 Farben des Displays gerundet, wie in der Firmware."""
    return (c >> 19 & 0x1F) << 19 | (c >> 10 & 0x3F) << 10 | (c >> 3 & 0x1F) << 3


BLACK, WHITE, LIGHT, GRAY = 0, rgb(0xEFEFEF), rgb(0xD1D1D1), rgb(0xB3B3B3)
DIM, TRACK, GREEN, ORANGE = rgb(0x878787), rgb(0x2C2C2C), rgb(0x97C459), rgb(0xEF9F27)
BLUE, MAGENTA, RED, DARK = rgb(0x378ADD), rgb(0xD4537E), rgb(0xE24B4A), rgb(0x412402)
OVERVIEW, LIMITS, SESSIONS, USAGE, NOTE, PAGES = range(6)


def load_font():
    """Die 6x8-Schrift der Firmware: 256 Zeichen mit je 5 Spalten. Leer = nicht gefunden."""
    for p in glob.glob(os.path.join(HERE, "..", "firmware", ".pio", "libdeps", "*",
                                    "Adafruit GFX Library", "**", "glcdfont.c"), recursive=True):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                body = re.split(r"font\[\]\s*PROGMEM\s*=\s*\{", f.read(), 1)[1].split("};", 1)[0]
            data = bytes(int(x, 16) for x in re.findall(r"0x([0-9A-Fa-f]{2})", body))
            if len(data) >= 1280:
                return data
        except (OSError, IndexError, ValueError):
            continue
    return b""


def color_of(s):
    return {"W": GREEN, "I": ORANGE, "w": ORANGE, "d": ORANGE, "s": ORANGE, "D": BLUE,
            "S": MAGENTA, "E": RED, "X": RED}.get(s, DIM)


def percent(pct):
    return "-" if pct is None or pct < 0 else f"{pct}%"


def span(label, minutes):
    if minutes is None or minutes < 0:
        return label
    if minutes < 120:
        return f"{label} noch {minutes} min"
    return f"{label} noch {minutes // 60} h" if minutes < 2880 else f"{label} noch {minutes // 1440} T"


class Board:
    """Was die Firmware tut: Zeile annehmen, Seite waehlen, zeichnen."""
    font = None

    def __init__(self):
        if Board.font is None:
            Board.font = load_font()
        self.px = [BLACK] * (W * H)
        self.state, self.d, self.page = "X", {}, OVERVIEW
        self.asking = self.ask_seen = False
        self.last_rx = self.last_press = self.ask_since = self.state_since = 0.0

    # ---- Zeichnen, wie die Hilfen in der Firmware ----

    def rect(self, x, y, w_, h_, c):
        for yy in range(max(0, y), min(H, y + h_)):
            a, b = max(0, x), min(W, x + w_)
            if a < b:
                self.px[yy * W + a:yy * W + b] = [c] * (b - a)

    def text(self, x, y, size, c, s):
        for ch in s.encode("cp437", "replace"):
            for i in range(5):
                col = self.font[ch * 5 + i] if self.font else 0
                for j in range(8):
                    if col >> j & 1:
                        self.rect(x + i * size, y + j * size, size, size, c)
            x += 6 * size

    def text_r(self, right, y, size, c, s):
        self.text(right - len(s) * 6 * size, y, size, c, s)

    def bar(self, x, y, w_, h_, pct):
        self.rect(x, y, w_, h_, TRACK)
        if pct is None or pct < 0:
            return
        pct = min(pct, 100)
        self.rect(x, y, w_ * pct // 100, h_, RED if pct >= 90 else ORANGE if pct >= 70 else LIGHT)

    def dot(self, x, y, c):
        self.rect(x + 1, y, 4, 6, c)
        self.rect(x, y + 1, 6, 4, c)

    # ---- Seiten ----

    def page_overview(self):
        d, ses = self.d, self.d.get("ses") or []
        n_open, n_work = (d.get("n") or [0, 0, 0])[:2]
        s = self.state
        if s == "0":
            s = "W" if n_work else "D"
        c = DIM if self.state == "0" else color_of(self.state)
        if self.asking:
            t = "Frage"
        elif s == "W":
            t = f"{n_work} arbeiten" if n_work > 1 else f"{n_work} arbeitet" if n_work else "arbeitet"
        elif s in "SE":
            t = "Skript" if s == "S" else "Fehler"
        else:
            t = "Leerlauf" if self.state == "0" else "fertig"
        self.text(10, 3, 2, c, t)
        self.text_r(158, 11, 1, GRAY, f"/{n_open}")
        if ses:
            self.text(10, 23, 1, WHITE, ses[0][2][:24])
        values = [ses[0][1] if ses else -1, d.get("h5"), d.get("wk")]
        for i, (label, v) in enumerate(zip(("Kontext", "5 Std.", "Woche"), values)):
            y = 38 + i * 14
            self.text(10, y, 1, GRAY, label)
            self.bar(56, y, 68, 7, v)
            self.text_r(158, y, 1, WHITE, percent(v))

    def page_ask(self, now):
        n_work = (self.d.get("n") or [0, 0, 0])[1]
        self.rect(0, 0, W, H, ORANGE)
        self.text(6, 4, 3, DARK, "Frage")
        for status, _, name in self.d.get("ses") or []:
            if status == "I":
                name = name[:24]
                self.text(6, 32 if len(name) <= 12 else 36, 2 if len(name) <= 12 else 1, DARK, name)
                break
        minutes = int((now - self.ask_since) // 60)
        self.text(6, 54, 1, DARK, f"wartet seit {minutes} min" if minutes else "wartet seit eben")
        if n_work:
            self.text_r(156, 68, 1, DARK, f"+{n_work} arbeiten" if n_work > 1 else f"+{n_work} arbeitet")

    def page_limits(self):
        d = self.d
        if d.get("h5") is None and d.get("wk") is None:
            self.text(10, 30, 1, GRAY, "keine Limits")
            return
        rows = [(span("5 Std.", d.get("h5r")), d.get("h5")), (span("Woche", d.get("wkr")), d.get("wk")),
                ("Woche Modell", d.get("wm"))]
        for i, (label, v) in enumerate(rows):
            y = 2 + i * 26
            if v is None or v < 0:
                continue
            self.text(10, y + 1, 1, GRAY, label)
            self.text_r(156, y, 2, WHITE, percent(v))
            self.bar(10, y + 18, 146, 6, v)

    def page_sessions(self):
        ses = (self.d.get("ses") or [])[:4]
        if not ses:
            self.text(10, 30, 1, GRAY, "keine Sitzung")
            return
        for i, (status, ctx, name) in enumerate(ses):
            y = 2 + i * 19
            self.dot(9, y + 4, color_of(status))
            self.text(19, y + 3, 1, WHITE, name[:15])
            self.bar(112, y + 4, 24, 5, ctx)
            self.text_r(158, y + 3, 1, GRAY, percent(ctx))

    def page_usage(self):
        tok = int(self.d.get("tok") or 0)
        if tok >= 10000000:
            big = f"{tok // 1000000},{tok % 1000000 // 100000}"
        else:
            big = f"{tok // 1000000},{tok % 1000000 // 10000:02d}" if tok >= 1000000 else str(tok // 1000)
        self.text(10, 6, 3, WHITE, big)  # hoechstens vier Zeichen, daneben die Balken
        self.text(10, 34, 1, GRAY, "Mio. Tokens" if tok >= 1000000 else "Tsd. Tokens")
        self.text(10, 46, 1, DIM, "heute")
        wk7 = (list(self.d.get("wk7") or []) + [0] * 7)[:7]
        top, weekday = max(1, *wk7), int(self.d.get("wd") or 0)
        for i, v in enumerate(wk7):
            x, h_ = 86 + i * 10, 44 * v // top
            if v and not h_:
                h_ = 1
            c = WHITE if i == 6 else DIM
            self.rect(x, 64 - h_, 8, h_, c)
            self.text(x + 1, 70, 1, c, "MDMDFSS"[(weekday + 1 + i) % 7])

    def page_note(self):
        msg, pro = str(self.d.get("msg") or "")[:40], self.d.get("pro")
        self.text(10, 2, 1, GRAY, "Notiz")
        if not msg:
            self.text(10, 30, 1, DIM, "keine Notiz")
            return
        if len(msg) <= 12:
            self.text(10, 22, 2, WHITE, msg)
        else:
            cut = msg.rfind(" ", 1, 25) if len(msg) > 24 else 24  # am Wortende umbrechen
            cut = 24 if cut < 1 else cut
            self.text(10, 20, 1, WHITE, msg[:cut])
            self.text(10, 32, 1, WHITE, msg[cut:].lstrip(" ")[:24])
        if pro is not None and pro >= 0:
            self.rect(10, 62, 146, 8, TRACK)
            self.rect(10, 62, 146 * min(pro, 100) // 100, 8, GREEN)

    def draw(self, now):
        self.tick(now)
        self.px = [BLACK] * (W * H)
        if self.state == "X":
            self.rect(0, 0, 5, 80, RED)
            self.text(10, 3, 2, RED, "kein Dienst")
            self.text(10, 26, 1, GRAY, "PC-Programm fehlt")
        elif self.asking and not self.ask_seen:
            self.page_ask(now)
        else:
            self.rect(0, 0, 5, 80, DIM if self.state == "0" else color_of(self.state))
            (self.page_overview, self.page_limits, self.page_sessions, self.page_usage,
             self.page_note)[self.page]()
        return self.px

    # ---- Eingang und Taste ----

    def feed(self, data, now):
        """Eine Zeile vom PC, als Woerterbuch."""
        s = str(data.get("s") or "")[:1]
        if not s or s not in "WIDE0wdSs":
            return
        self.d, ask = data, s in "Iwds"
        if ask and not self.asking:
            self.ask_since, self.ask_seen = now, False
        if s != self.state:
            self.state_since = now
        self.state, self.asking, self.last_rx = s, ask, now

    def press(self, now):
        self.last_press = now
        if self.asking and not self.ask_seen:
            self.ask_seen, self.page = True, OVERVIEW
        else:
            self.page = (self.page + 1) % PAGES

    def tick(self, now):
        if self.state != "X" and now - self.last_rx > PC_TIMEOUT:
            self.state, self.asking = "X", False
        if self.page != OVERVIEW and now - self.last_press > PAGE_BACK:
            self.page = OVERVIEW

    def led(self, now):
        """Farbe und Helligkeit der LED, wie showLed() in der Firmware. (None, 0) = aus."""
        t, s = (now - self.state_since) * 1000, self.state

        def pulse(period):  # weiches Pulsieren zwischen 8 und 100 Prozent
            return 0.08 + 0.92 * (0.5 - 0.5 * math.cos(t * 2 * math.pi / period)) ** 2

        if s in ("w", "s", "d"):  # je ein Puls orange, dann die zweite Farbe
            second = {"w": GREEN, "s": MAGENTA, "d": BLUE}[s]
            return (ORANGE if t % 3200 < 1600 else second), pulse(1600)
        if s in ("W", "I", "S", "D"):
            return color_of(s), pulse({"W": 2500, "I": 1200, "S": 2500, "D": 4000}[s])
        return (RED, 1.0) if s in ("X", "E") else (None, 0.0)


def tooltip(d, state):
    n = d.get("n") or [0, 0, 0]
    parts = [f"Claude: {n[1]} arbeiten, {n[2]} fragen, {n[0]} offen" if state != "X" else "Claude: kein Dienst"]
    if d.get("h5") is not None:
        parts.append(f"5 Std. {d['h5']} %")
    if d.get("wk") is not None:
        parts.append(f"Woche {d['wk']} %")
    return " \u00b7 ".join(parts)[:120]


# ---- Symbol im Infobereich, nur Windows ----

u32, g32, s32, k32 = (ctypes.WinDLL(n) for n in ("user32", "gdi32", "shell32", "kernel32"))
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                ("hCursor", w.HANDLE), ("hbrBackground", w.HANDLE), ("lpszMenuName", w.LPCWSTR),
                ("lpszClassName", w.LPCWSTR)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", w.BOOL), ("xHotspot", w.DWORD), ("yHotspot", w.DWORD),
                ("hbmMask", w.HBITMAP), ("hbmColor", w.HBITMAP)]


class NOTIFYICONDATA(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
                ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
                ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", w.HICON)]


u32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u32.DefWindowProcW.restype = LRESULT
u32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + [
    w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
u32.CreateWindowExW.restype = w.HWND
u32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASS)]
u32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
u32.CreateIconIndirect.restype = w.HICON
u32.DestroyIcon.argtypes = [w.HICON]
u32.CreatePopupMenu.restype = w.HMENU
u32.AppendMenuW.argtypes = [w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR]
u32.TrackPopupMenu.argtypes = [w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.LPVOID]
u32.DestroyMenu.argtypes = [w.HMENU]
u32.SetForegroundWindow.argtypes = [w.HWND]
u32.DestroyWindow.argtypes = [w.HWND]
g32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, w.UINT, w.UINT, ctypes.c_void_p]
g32.CreateBitmap.restype = w.HBITMAP
g32.DeleteObject.argtypes = [w.HANDLE]
s32.Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(NOTIFYICONDATA)]
k32.GetModuleHandleW.restype = w.HINSTANCE
WM_DESTROY, WM_CLOSE, WM_APP, WM_LBUTTONUP, WM_RBUTTONUP = 0x0002, 0x0010, 0x8000, 0x0202, 0x0205


def make_icon(color, level=LEVELS, size=32):
    """Kreis in einer Farbe, level von LEVELS so deckend. Ohne Farbe nur ein grauer Ring."""
    r, mid, bits = size / 2 - 1.5, (size - 1) / 2, bytearray(size * size * 4)
    clear = bytearray(b"\xff" * (size * size // 8))  # 1 = durchsichtig
    c, a = (DIM, 255) if color is None else (color, 255 * level // LEVELS)
    pixel = bytes(((c & 255) * a // 255, (c >> 8 & 255) * a // 255, (c >> 16) * a // 255, a))
    for y in range(size):
        for x in range(size):
            dist = ((x - mid) ** 2 + (y - mid) ** 2) ** 0.5
            if dist > r or (color is None and dist < r - 3.5):
                continue
            bits[(y * size + x) * 4:(y * size + x) * 4 + 4] = pixel
            clear[(y * size + x) // 8] &= ~(0x80 >> x % 8) & 255
    color = g32.CreateBitmap(size, size, 1, 32, bytes(bits))
    mask = g32.CreateBitmap(size, size, 1, 1, bytes(clear))
    icon = u32.CreateIconIndirect(ctypes.byref(ICONINFO(True, 0, 0, mask, color)))
    g32.DeleteObject(color)
    g32.DeleteObject(mask)
    return icon


class Tray:
    """Eigener Thread mit eigenem Fenster. Meldet 'click' und 'quit' in events."""

    def __init__(self):
        self.events, self.hwnd, self.icon, self.ready = queue.Queue(), None, None, threading.Event()
        self.icons = {}  # (Farbe, Stufe) -> fertiges Symbol, damit das Pulsieren nichts kostet
        threading.Thread(target=self.run, daemon=True).start()
        self.ready.wait(5)

    def data(self, flags, tip=""):
        d = NOTIFYICONDATA()
        d.cbSize, d.hWnd, d.uID, d.uFlags = ctypes.sizeof(d), self.hwnd, 1, flags
        d.uCallbackMessage, d.hIcon, d.szTip = WM_APP + 1, self.icon or 0, tip
        return ctypes.byref(d)

    def run(self):
        self.proc = WNDPROC(self.on_message)  # muss am Leben bleiben
        cls = WNDCLASS()
        cls.lpfnWndProc, cls.hInstance = self.proc, k32.GetModuleHandleW(None)
        cls.lpszClassName = f"ClaudeStatusAnzeige{os.getpid()}"
        u32.RegisterClassW(ctypes.byref(cls))
        self.hwnd = u32.CreateWindowExW(0, cls.lpszClassName, "Claude-Status", 0, 0, 0, 0, 0,
                                        None, None, cls.hInstance, None)
        self.restart = u32.RegisterWindowMessageW("TaskbarCreated")  # Explorer neu gestartet
        self.icon = self.icons[None, 0] = make_icon(None)
        added = s32.Shell_NotifyIconW(0, self.data(7, "Claude-Status"))
        print("Symbol im Infobereich:", "da" if added and self.icon else "fehlgeschlagen", flush=True)
        self.ready.set()
        msg = w.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

    def on_message(self, hwnd, msg, wparam, lparam):
        if msg == WM_APP + 1 and lparam == WM_LBUTTONUP:
            self.events.put("click")
        elif msg == WM_APP + 1 and lparam == WM_RBUTTONUP:
            menu, at = u32.CreatePopupMenu(), w.POINT()
            u32.AppendMenuW(menu, 0, 1, "Display zeigen oder verstecken")
            u32.AppendMenuW(menu, 0, 2, "Beenden")
            u32.GetCursorPos(ctypes.byref(at))
            u32.SetForegroundWindow(hwnd)  # sonst schliesst das Menue nicht bei Klick daneben
            choice = u32.TrackPopupMenu(menu, 0x0100, at.x, at.y, 0, hwnd, None)  # gibt die Wahl zurueck
            u32.DestroyMenu(menu)
            if choice:
                self.events.put("click" if choice == 1 else "quit")
        elif msg == getattr(self, "restart", -1):
            s32.Shell_NotifyIconW(0, self.data(7, "Claude-Status"))
        elif msg == WM_CLOSE:
            s32.Shell_NotifyIconW(2, self.data(0))
            u32.DestroyWindow(hwnd)
        elif msg == WM_DESTROY:
            u32.PostQuitMessage(0)
        else:
            return u32.DefWindowProcW(hwnd, msg, wparam, lparam)
        return 0

    def show(self, color, level, tip):
        """level von LEVELS so hell. color None = aus."""
        key = (color, level if color is not None else 0)
        if key not in self.icons:
            self.icons[key] = make_icon(color, level)
        self.icon = self.icons[key]
        s32.Shell_NotifyIconW(1, self.data(6, tip))

    def close(self):
        u32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)


# ---- Fenster, Aufnahme, Ablauf ----

class Window:
    def __init__(self, board, settings=None):
        """settings = Datei, in der die gewaehlte Groesse steht."""
        import tkinter as tk
        self.tk, self.board, self.shown, self.settings = tk, board, None, settings
        self.now, self.zoom = time.time, 1
        try:
            with open(settings, encoding="utf-8") as f:
                self.zoom = int(json.load(f)["zoom"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        self.zoom = self.zoom if self.zoom in ZOOMS else 1
        self.root = root = tk.Tk()
        root.title("Claude-Status" if Board.font else "Claude-Status: Schrift fehlt, Firmware einmal bauen")
        root.resizable(False, False)
        root.attributes("-topmost", True)
        root.configure(bg="#1c1c1c")
        root.protocol("WM_DELETE_WINDOW", root.withdraw)
        self.label = tk.Label(root, bd=0, cursor="hand2")
        self.label.pack(side="left", padx=8, pady=8)
        self.label.bind("<Button-1>", lambda e: (board.press(self.now()), self.draw(True)))
        self.choice, self.menu = tk.IntVar(value=self.zoom), tk.Menu(root, tearoff=0)
        for z in ZOOMS:
            self.menu.add_radiobutton(label=f"{z}-fach" if z > 1 else "Originalgr\u00f6\u00dfe, 160 \u00d7 80",
                                      variable=self.choice, value=z, command=self.resize)
        for part in (self.label, root):
            part.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        root.update_idletasks()
        self.place(root.winfo_screenwidth() - 24, root.winfo_screenheight() - 90)
        root.withdraw()

    def place(self, right=None, bottom=None):
        """Setzt die Groesse. Die Ecke unten rechts bleibt, wo sie ist."""
        if right is None:
            w_, h_, x, y = map(int, re.match(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", self.root.geometry()).groups())
            right, bottom = x + w_, y + h_
        w_, h_ = W * self.zoom + 16, H * self.zoom + 16
        self.root.geometry(f"{w_}x{h_}+{right - w_}+{bottom - h_}")

    def resize(self):
        self.zoom = self.choice.get()
        self.place()
        self.draw(True)
        try:
            with open(self.settings, "w", encoding="utf-8") as f:
                json.dump({"zoom": self.zoom}, f)
        except (OSError, TypeError):
            pass

    def toggle(self):
        if self.root.state() == "withdrawn":
            self.root.deiconify()
            self.root.lift()
            self.draw(True)
        else:
            self.root.withdraw()

    def draw(self, force=False):
        if self.root.state() == "withdrawn":
            return
        px = self.board.draw(self.now())
        key = hash(tuple(px))
        if not force and key == self.shown:
            return
        self.shown = key
        rows = " ".join("{" + " ".join(f"#{c:06x}" for c in px[y * W:(y + 1) * W]) + "}" for y in range(H))
        small = self.tk.PhotoImage(width=W, height=H)
        small.put(rows)
        self.image = small.zoom(self.zoom)
        self.label.configure(image=self.image)


class Recorder:
    """Schreibt die Zeile bei jedem Statuswechsel, sonst hoechstens alle 30 s."""

    def __init__(self, folder):
        self.folder, self.last, self.at = folder, None, 0

    def add(self, data, now):
        same_state = self.last is not None and self.last.get("s") == data.get("s")
        if data == self.last or (same_state and now - self.at < RECORD_EVERY):
            return
        self.last, self.at = data, now
        try:
            os.makedirs(self.folder, exist_ok=True)
            with open(os.path.join(self.folder, time.strftime("%Y-%m-%d.jsonl", time.localtime(now))),
                      "a", encoding="utf-8") as f:
                f.write(json.dumps(dict(t=round(now, 1), **data), separators=(",", ":")) + "\n")
        except OSError:
            pass


def live():
    import claude_light as cl, daten
    board, tray = Board(), Tray()
    win, data = Window(board, os.path.join(cl.STATE_DIR, "anzeige.einstellung")), daten.Collector()
    rec, shown = Recorder(os.path.join(cl.STATE_DIR, "aufnahme")), [None]

    def status():
        now = time.time()
        try:
            letter = cl.combined(viewed=cl.open_session() if cl.claude_in_view() else None)
            line = dict(s=letter, **data.snap)
            board.feed(line, now)
            rec.add(line, now)
        except Exception as e:  # die Anzeige soll weiterlaufen
            print("anzeige:", type(e).__name__, e, flush=True)
        board.tick(now)
        win.draw()
        win.root.after(500, status)

    def blink():  # der Kreis pulsiert wie die LED am Board
        color, v = board.led(time.time())
        look = (color, max(1, round(v * LEVELS)), tooltip(board.d, board.state))
        if look != shown[0]:
            shown[0] = look
            tray.show(*look)
        win.root.after(80, blink)

    def events():
        while not tray.events.empty():
            if tray.events.get() == "quit":
                tray.close()
                win.root.destroy()
                return
            win.toggle()
        win.root.after(100, events)

    status()
    blink()
    events()
    win.root.mainloop()


def replay(path, speed):
    with open(path, encoding="utf-8") as f:
        rows = [json.loads(x) for x in f if x.strip()]
    board = Board()
    win = Window(board)
    start, first, todo = time.time(), rows[0]["t"], list(rows)
    win.now = lambda: first + (time.time() - start) * speed
    win.root.deiconify()

    def step():
        now = win.now()
        while todo and todo[0]["t"] <= now:
            board.feed(todo.pop(0), now)
        if board.d:
            board.last_rx = now  # zwischen zwei Aufnahmen lief der PC weiter
        win.root.title(f"Aufnahme {time.strftime('%d.%m. %H:%M:%S', time.localtime(now))}"
                       + ("" if todo else "  (Ende)"))
        win.draw()
        win.root.after(100, step)

    step()
    win.root.mainloop()


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--abspielen", metavar="DATEI")
    a.add_argument("--tempo", type=float, default=30)
    a = a.parse_args()
    if a.abspielen:
        replay(a.abspielen, a.tempo)
    else:
        live()
