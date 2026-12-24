"""Tiny Windows keyboard helpers (ctypes only): read key state, send shortcuts, type text.

Polling GetAsyncKeyState is used instead of a global hook: it needs no admin rights, works the
same for real and injected keys, and cannot get silently unhooked by Windows.
"""
import ctypes
import threading
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

VK = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "windows": 0x5B, "win": 0x5B, "cmd": 0x5B,
    "space": 0x20, "esc": 0x1B, "escape": 0x1B, "enter": 0x0D, "tab": 0x09, "backspace": 0x08,
    "caps lock": 0x14, "capslock": 0x14, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "page up": 0x21, "page down": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    "left ctrl": 0xA2, "right ctrl": 0xA3, "left alt": 0xA4, "right alt": 0xA5,
    "left shift": 0xA0, "right shift": 0xA1, "lctrl": 0xA2, "rctrl": 0xA3, "lalt": 0xA4, "ralt": 0xA5,
    "\\": 0xDC, "pause": 0x13, "scroll lock": 0x91, "print screen": 0x2C,
}
# Mouse buttons (Windows numbers them 4 = Back / XBUTTON1, 5 = Forward / XBUTTON2)
VK.update({"mouse3": 0x04, "middle": 0x04, "mouse4": 0x05, "xbutton1": 0x05, "mouse5": 0x06, "xbutton2": 0x06})
MOUSE_VKS = {0x04, 0x05, 0x06}
for i in range(1, 25):
    VK[f"f{i}"] = 0x6F + i
for c in "abcdefghijklmnopqrstuvwxyz":
    VK[c] = ord(c.upper())
for c in "0123456789":
    VK[c] = ord(c)

# Extra "either side" modifier codes so left/right variants both count.
MODIFIER_EITHER = {0x5B: (0x5B, 0x5C)}


def vk_of(name):
    name = name.strip().lower()
    if name not in VK:
        raise ValueError(f"Unknown key '{name}' in hotkey. Examples: ctrl, alt, shift, windows, space, f9, a, esc")
    return VK[name]


def is_down(name):
    vk = vk_of(name) if isinstance(name, str) else name
    if vk in _mouse_state:  # button is owned by our mouse hook (swallowed, so Windows never sees it)
        return _mouse_state[vk]
    return any(user32.GetAsyncKeyState(v) & 0x8000 for v in MODIFIER_EITHER.get(vk, (vk,)))


def all_down(names):
    return all(is_down(n) for n in names)


# ---- SendInput ----
PUL = ctypes.POINTER(ctypes.c_ulong)


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", PUL)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", PUL)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


KEYUP, UNICODE, EXTENDED = 0x0002, 0x0004, 0x0001
EXTENDED_KEYS = {0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x5B, 0x5C}


def _send(vk=0, scan=0, flags=0):
    i = INPUT(type=1)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, None)
    user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


def key_event(vk, up=False):
    flags = (KEYUP if up else 0) | (EXTENDED if vk in EXTENDED_KEYS else 0)
    _send(vk=vk, flags=flags)


def send_combo(combo):
    """send_combo('ctrl+v'): press all keys in order, release in reverse."""
    vks = [vk_of(p) for p in combo.split("+")]
    for v in vks:
        key_event(v)
    for v in reversed(vks):
        key_event(v, up=True)


def type_text(text, delay=0.002):
    """Type text as Unicode keystrokes (works in most apps; slower than pasting)."""
    for ch in text.replace("\r\n", "\n"):
        if ch == "\n":
            send_combo("enter")
        else:
            raw = ch.encode("utf-16-le")
            for i in range(0, len(raw), 2):  # surrogate pairs become two units
                u = int.from_bytes(raw[i:i + 2], "little")
                _send(scan=u, flags=UNICODE)
                _send(scan=u, flags=UNICODE | KEYUP)
        if delay:
            time.sleep(delay)


# ---- mouse side buttons: swallow them with a low-level hook so the browser doesn't also go back/forward ----
_mouse_state = {}
_hook_refs = {}
_swallow = [True]
_wanted = set()      # X buttons (0x05 / 0x06) the hook currently swallows


def set_mouse_swallow(on):
    """When off, the hooked mouse buttons pass through to Windows/other apps as if we weren't here."""
    _swallow[0] = bool(on)
    for vk in list(_mouse_state):
        _mouse_state[vk] = False


def start_mouse_hook(button_names):
    """Swallow the given mouse buttons (e.g. ['mouse5']) and track their state. Returns True if installed."""
    wanted = {vk_of(n) for n in button_names if vk_of(n) in (0x05, 0x06)}  # only X buttons can be hooked this way
    for vk in list(_mouse_state):
        if vk not in wanted:
            _mouse_state.pop(vk, None)  # no longer a shortcut: let Windows see it again
    _wanted.clear()
    _wanted.update(wanted)
    for vk in wanted:
        _mouse_state.setdefault(vk, False)
    if not wanted or "thread" in _hook_refs:
        return _hook_refs.get("ok", True) if wanted else False
    ready = threading.Event()
    result = {}

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("pt", POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = ctypes.c_void_p
    user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t

    def proc(nCode, wParam, lParam):
        try:
            if nCode >= 0 and wParam in (0x020B, 0x020C):  # WM_XBUTTONDOWN / WM_XBUTTONUP
                data = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                vk = 0x05 if (data.mouseData >> 16) & 0xFFFF == 1 else 0x06
                if vk in _wanted and _swallow[0]:
                    _mouse_state[vk] = wParam == 0x020B
                    return 1  # swallow
        except Exception:
            pass
        return user32.CallNextHookEx(None, nCode, wParam, lParam)

    def run():
        cb = HOOKPROC(proc)
        _hook_refs["cb"] = cb
        h = user32.SetWindowsHookExW(14, cb, None, 0)  # WH_MOUSE_LL
        result["ok"] = _hook_refs["ok"] = bool(h)
        ready.set()
        if not h:
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    t = threading.Thread(target=run, daemon=True)
    _hook_refs["thread"] = t
    t.start()
    ready.wait(3)
    if not result.get("ok"):
        for vk in wanted:
            _mouse_state.pop(vk, None)  # fall back to plain polling (button will also reach other apps)
    return bool(result.get("ok"))
