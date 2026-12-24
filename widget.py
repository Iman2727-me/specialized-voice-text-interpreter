"""The floating Specialized Voice-Text Interpreter widget.

- Visible while the app is ON, hidden while it's OFF.
- A small dark pill with one gradient line. The line is flat, except while recording AND sound is
  heard: then it plays a gentle flowing wave (it doesn't try to follow your voice). While thinking,
  the line stays flat and a soft light slides along it.
- Drag it anywhere (position is remembered). Click = start/stop dictation. Right-click = menu.
- It never takes keyboard focus, so your text still goes to the app you were typing in.
- Drawn with Pillow at 4x and scaled down, so the line and edges are smooth (Tk's own lines aren't
  anti-aliased). Runs its own Tk thread; call post() / set_visible() from any thread.
"""
import ctypes
import math
import queue
import threading
import time
from ctypes import wintypes

from PIL import Image, ImageDraw, ImageFont

SS = 4                                   # supersampling factor
BG = (28, 28, 30)
BORDER, BORDER_HOT, BORDER_WORK = (58, 58, 60), (107, 107, 112), (134, 102, 42)   # faint amber = thinking
TEXT = (242, 242, 247)
ACCENT1, ACCENT2 = (120, 86, 255), (0, 200, 255)   # same violet -> cyan as the app icon
DOT = {"green": (50, 215, 75), "grey": (142, 142, 147), "amber": (255, 179, 64), "blue": (0, 170, 255)}

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_LAYERED = 0x8000000, 0x80, 0x8, 0x80000


def _dpi_scale():
    try:
        return max(1.0, ctypes.windll.user32.GetDpiForSystem() / 96.0)
    except Exception:
        return 1.0


def _virtual_screen():
    m = ctypes.windll.user32.GetSystemMetrics
    x, y = m(76), m(77)
    return x, y, x + m(78), y + m(79)


def _primary_work_area():
    r = wintypes.RECT()
    ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
    return r.left, r.top, r.right, r.bottom


_fonts = {}


def _font(px):
    if px not in _fonts:
        for name in ("seguisb.ttf", "segoeui.ttf", "arial.ttf"):
            try:
                _fonts[px] = ImageFont.truetype(name, px)
                break
            except Exception:
                continue
        else:
            _fonts[px] = ImageFont.load_default()
    return _fonts[px]


def _gradient(width, height, shimmer=None):
    """Horizontal violet -> cyan gradient; `shimmer` (0..1) adds a soft light at that position."""
    row = []
    for x in range(width):
        u = x / max(1, width - 1)
        c = [a + (b - a) * u for a, b in zip(ACCENT1, ACCENT2)]
        if shimmer is not None:
            c = [v * 0.7 + bg * 0.3 for v, bg in zip(c, BG)]
            g = math.exp(-((u - shimmer) / 0.11) ** 2) * 0.45
            c = [v + (255 - v) * g for v in c]
        row.append(tuple(int(v) for v in c))
    img = Image.new("RGB", (width, 1))
    img.putdata(row)
    return img.resize((width, height), Image.NEAREST)


def wave_points(x0, x1, cy, amp, phase, n=96):
    """Points of the line: flat when amp == 0, otherwise a smooth flowing wave tapered at both ends."""
    pts = []
    for i in range(n + 1):
        u = i / n
        env = math.sin(math.pi * u) ** 1.5
        y = cy + amp * env * (math.sin(2 * math.pi * 1.35 * u - phase) * 0.8
                              + math.sin(2 * math.pi * 2.6 * u + phase * 1.3) * 0.2)
        pts.append((x0 + (x1 - x0) * u, y))
    return pts


def render(W, H, s, *, amp=0.0, phase=0.0, shimmer=None, outline=BORDER, toast=None):
    """One frame of the widget: a premultiplied-alpha ("RGBa") image, transparent outside the pill."""
    bw, bh = W * SS, H * SS
    img = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((SS // 2, SS // 2, bw - 1 - SS // 2, bh - 1 - SS // 2), radius=bh / 2 - SS,
                        fill=BG, outline=outline, width=max(SS, int(1.0 * s * SS)))
    if toast:
        text, dot = toast
        cx, cy, r = 18 * s * SS, bh / 2, 4.5 * s * SS
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=DOT.get(dot, DOT["grey"]))
        d.text((32 * s * SS, cy), text, fill=TEXT, font=_font(int(12.5 * s * SS)), anchor="lm")
    else:
        x0, x1 = 14 * s * SS, bw - 14 * s * SS
        stroke = 2.4 * s * SS
        mask = Image.new("L", (bw, bh), 0)
        md = ImageDraw.Draw(mask)
        pts = wave_points(x0, x1, bh / 2, amp * SS, phase)
        md.line(pts, fill=255, width=int(stroke), joint="curve")
        for px, py in (pts[0], pts[-1]):  # round caps
            md.ellipse((px - stroke / 2, py - stroke / 2, px + stroke / 2, py + stroke / 2), fill=255)
        img.paste(_gradient(bw, bh, shimmer), (0, 0), mask)
    return img.convert("RGBa").resize((W, H), Image.BOX)


class _LayeredWindow:
    """Shows a premultiplied RGBa image as a smooth, per-pixel-transparent window (UpdateLayeredWindow)."""

    def __init__(self, hwnd):
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        vp = ctypes.c_void_p
        u.GetDC.restype = vp
        u.GetDC.argtypes = [vp]
        g.CreateCompatibleDC.restype = vp
        g.CreateCompatibleDC.argtypes = [vp]
        g.CreateDIBSection.restype = vp
        g.CreateDIBSection.argtypes = [vp, vp, wintypes.UINT, ctypes.POINTER(vp), vp, wintypes.DWORD]
        g.SelectObject.restype = vp
        g.SelectObject.argtypes = [vp, vp]
        g.DeleteObject.argtypes = [vp]
        u.UpdateLayeredWindow.argtypes = [vp, vp, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
                                          vp, ctypes.POINTER(wintypes.POINT), wintypes.DWORD, vp, wintypes.DWORD]
        u.UpdateLayeredWindow.restype = wintypes.BOOL
        self.u, self.g, self.hwnd = u, g, hwnd
        ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
        u.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED)
        self.screen = u.GetDC(None)
        self.mem = g.CreateCompatibleDC(self.screen)
        self.size, self.bmp, self.bits = None, None, ctypes.c_void_p()

        class BLEND(ctypes.Structure):
            _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte), ("fmt", ctypes.c_ubyte)]
        self.blend = BLEND(0, 0, 255, 1)  # AC_SRC_OVER, per-pixel alpha

    def show(self, img, x, y):
        w, h = img.size
        if (w, h) != self.size:
            class BMIH(ctypes.Structure):
                _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                            ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]
            bmi = BMIH(ctypes.sizeof(BMIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)  # top-down 32-bit
            bits = ctypes.c_void_p()
            bmp = self.g.CreateDIBSection(self.mem, ctypes.addressof(bmi), 0, ctypes.byref(bits), None, 0)
            self.g.SelectObject(self.mem, bmp)
            if self.bmp:
                self.g.DeleteObject(self.bmp)
            self.bmp, self.bits, self.size = bmp, bits, (w, h)
        r, g_, b, a = img.split()
        data = Image.merge("RGBA", (b, g_, r, a)).tobytes()  # Windows wants BGRA, premultiplied
        ctypes.memmove(self.bits, data, len(data))
        pt, src, sz = wintypes.POINT(int(x), int(y)), wintypes.POINT(0, 0), wintypes.SIZE(w, h)
        return bool(self.u.UpdateLayeredWindow(self.hwnd, self.screen, ctypes.byref(pt), ctypes.byref(sz), self.mem,
                                                ctypes.byref(src), 0, ctypes.addressof(self.blend), 2))  # ULW_ALPHA


class FloatingWidget:
    def __init__(self, level_fn, pos=None, on_click=None, on_menu=None, on_moved=None, is_recording=None):
        self.level_fn = level_fn
        self.on_click = on_click or (lambda: None)
        self.on_menu = on_menu or (lambda action: None)
        self.on_moved = on_moved or (lambda x, y: None)
        self.is_recording = is_recording or (lambda: False)
        self.start_pos = pos
        self.q = queue.Queue()
        self.ok = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    # ----- thread-safe API -----
    def post(self, kind, text="", duration=0.0):
        """kind: idle | recording | working | toast:<green|grey|amber|blue>"""
        self.q.put((kind, text, duration))

    def set_visible(self, visible):
        self.q.put(("visible", bool(visible), 0))

    def stop(self):
        self.q.put(("quit", "", 0))

    # ----- Tk thread -----
    def _run(self):
        try:
            import tkinter as tk
            self.tk = tk
            s = self.s = _dpi_scale()
            root = self.root = tk.Tk()
            root.withdraw()
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.configure(bg="black")
            self.canvas = tk.Canvas(root, bg="black", highlightthickness=0, bd=0, cursor="hand2")
            self.canvas.pack(fill="both", expand=True)
            self.base = "idle"
            self.visible = self.want_visible = False
            self.toast = None                    # (text, dot, until, width)
            self.state_since = self.last_frame = time.time()
            self.amp = self.phase = 0.0
            self.floor, self.heard_until = 1.0, 0.0
            self.hot = False
            self.W = self.H = 0
            left, top, right, bottom = _primary_work_area()
            self.cx, self.cy = (left + right) // 2, top + int(34 * s)
            if self.start_pos and self._on_screen(*self.start_pos):
                self.cx, self.cy = int(self.start_pos[0]), int(self.start_pos[1])
            c = self.canvas
            c.bind("<ButtonPress-1>", self._press)
            c.bind("<B1-Motion>", self._motion)
            c.bind("<ButtonRelease-1>", self._release)
            c.bind("<ButtonPress-3>", self._menu)
            c.bind("<Enter>", lambda e: setattr(self, "hot", True))
            c.bind("<Leave>", lambda e: setattr(self, "hot", False))
            self._drag = None
            root.update_idletasks()
            self._no_activate()
            u = ctypes.windll.user32
            self.layered = _LayeredWindow(u.GetParent(root.winfo_id()) or root.winfo_id())
            root.after(20, self._tick)
            root.mainloop()
        except Exception as e:
            self.ok = False
            print(f"widget disabled: {e}")

    def _no_activate(self):
        try:
            u = ctypes.windll.user32
            hwnd = u.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            style = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
            u.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)
        except Exception:
            pass

    def _on_screen(self, x, y):
        l, t, r, b = _virtual_screen()
        return l <= x <= r - 10 and t <= y <= b - 10

    def _size_for(self):
        s = self.s
        if self.toast:
            return int(32 * s + self.toast[3] + 16 * s), int(30 * s)
        return int(66 * s), int(30 * s)  # same small size when idle, recording and thinking

    def _text_width(self, text):
        return _font(int(12.5 * self.s * SS)).getlength(text) / SS

    def _place(self):
        W, H = self._size_for()
        if (W, H) != (self.W, self.H):
            self.W, self.H = W, H
            self.canvas.config(width=W, height=H)
        self.root.geometry(f"{W}x{H}+{int(self.cx - W / 2)}+{int(self.cy - H / 2)}")

    def _show(self, on):
        if on and not self.visible:
            self._place()
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self._no_activate()
        elif not on and self.visible:
            self.root.withdraw()
        self.visible = on

    # ----- mouse -----
    def _press(self, e):
        self._drag = [e.x_root, e.y_root, self.cx, self.cy, False]

    def _motion(self, e):
        if not self._drag:
            return
        x0, y0, cx0, cy0, moved = self._drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if moved or abs(dx) > 4 or abs(dy) > 4:
            self._drag[4] = True
            self.cx, self.cy = cx0 + dx, cy0 + dy
            self._place()

    def _release(self, e):
        d, self._drag = self._drag, None
        if not d:
            return
        if d[4]:
            self.on_moved(int(self.cx), int(self.cy))
        else:
            self.on_click()

    def _menu(self, e):
        m = self.tk.Menu(self.root, tearoff=0)
        m.add_command(label="Stop dictation" if self.is_recording() else "Start dictation",
                      command=lambda: self.on_menu("toggle_record"))
        m.add_command(label="Copy last dictation", command=lambda: self.on_menu("copy_last"))
        m.add_separator()
        m.add_command(label="Tune to my voice...", command=lambda: self.on_menu("tune"))
        m.add_command(label="Settings...", command=lambda: self.on_menu("settings"))
        m.add_command(label="Turn off", command=lambda: self.on_menu("off"))
        m.add_command(label="Hide this widget", command=lambda: self.on_menu("hide_widget"))
        m.add_separator()
        m.add_command(label="Quit", command=lambda: self.on_menu("quit"))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    # ----- frame loop -----
    def _tick(self):
        try:
            while True:
                try:
                    kind, arg, dur = self.q.get_nowait()
                except queue.Empty:
                    break
                if kind == "quit":
                    self.root.destroy()
                    return
                if kind == "visible":
                    self.want_visible = arg
                    if not arg and not self.toast:
                        self._show(False)
                    elif arg:
                        self._show(True)
                elif kind in ("idle", "recording", "working"):
                    if kind != self.base:
                        self.base, self.state_since = kind, time.time()
                        if kind == "recording":
                            self.amp, self.floor, self.heard_until = 0.0, 1.0, 0.0
                    if kind == "recording":
                        self.toast = None
                    if self.visible:
                        self._place()
                elif kind.startswith("toast:"):
                    dot = kind.split(":", 1)[1]
                    self.toast = (arg, dot, time.time() + (dur or 1.6), self._text_width(arg))
                    self._show(True)
                    self._place()
            if self.toast and time.time() >= self.toast[2]:
                self.toast = None
                if not self.want_visible:
                    self._show(False)
                elif self.visible:
                    self._place()
            if self.visible:
                self._draw()
        except Exception as e:
            print(f"widget error: {e}")
        self.root.after(20, self._tick)

    def _draw(self):
        s, W, H = self.s, self.W, self.H
        now = time.time()
        dt, self.last_frame = min(0.1, now - self.last_frame), now
        amp_target = 0.0
        if self.base == "recording" and not self.toast:
            # sound heard -> play the wave; quiet -> ease back to flat. It doesn't follow your voice.
            lvl = max(0.0, min(1.0, float(self.level_fn())))
            self.floor = min(lvl, self.floor + 0.025 * dt, 0.45)  # background noise level
            if lvl > self.floor + 0.12:
                self.heard_until = now + 0.5                      # bridge the gaps between words
            amp_target = 1.0 if now < self.heard_until else 0.0
        k = 1 - math.exp(-dt / (0.22 if amp_target > self.amp else 0.45))
        self.amp += (amp_target - self.amp) * k
        if self.amp < 0.003 and amp_target == 0.0:
            self.amp = 0.0
        self.phase += dt * 3.2
        outline = BORDER_WORK if self.base == "working" else (BORDER_HOT if self.hot else BORDER)
        shimmer = ((now - self.state_since) * 0.45) % 1.4 - 0.2 if self.base == "working" and not self.toast else None
        img = render(W, H, s, amp=self.amp * (H / 2 - 6 * s) * 0.62, phase=self.phase, shimmer=shimmer,
                     outline=outline, toast=(self.toast[0], self.toast[1]) if self.toast else None)
        if not self.layered.show(img, self.cx - W / 2, self.cy - H / 2):
            print("widget: UpdateLayeredWindow failed")
