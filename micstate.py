"""Is the microphone muted? Reads Windows' mute switch on the default recording device (Core Audio,
plain ctypes COM, no extra packages). Also returns True when there is no recording device at all."""
import ctypes
from ctypes import wintypes

_ole32 = ctypes.windll.ole32


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, text):
        super().__init__()
        _ole32.CLSIDFromString(ctypes.c_wchar_p("{" + text + "}"), ctypes.byref(self))


CLSID_MMDeviceEnumerator = GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_IMMDeviceEnumerator = GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_IAudioEndpointVolume = GUID("5CDF2C82-841E-4546-9722-0CF74078229A")
CLSCTX_ALL = 0x17
E_CAPTURE, E_CONSOLE = 1, 0


def _method(ptr, index, restype, *argtypes):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])


def _release(ptr):
    if ptr:
        _method(ptr, 2, ctypes.c_ulong)(ptr)


_initialized = set()


def is_muted():
    """True = muted (or no microphone), False = live, None = couldn't tell."""
    import threading
    tid = threading.get_ident()
    if tid not in _initialized:
        _ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED (fine if already initialized)
        _initialized.add(tid)
    enum = ctypes.c_void_p()
    dev = ctypes.c_void_p()
    vol = ctypes.c_void_p()
    try:
        if _ole32.CoCreateInstance(ctypes.byref(CLSID_MMDeviceEnumerator), None, CLSCTX_ALL,
                                   ctypes.byref(IID_IMMDeviceEnumerator), ctypes.byref(enum)) != 0:
            return None
        hr = _method(enum, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
            enum, E_CAPTURE, E_CONSOLE, ctypes.byref(dev))  # GetDefaultAudioEndpoint
        if hr != 0 or not dev:
            return True  # no recording device at all
        hr = _method(dev, 3, ctypes.c_long, ctypes.POINTER(GUID), wintypes.DWORD, ctypes.c_void_p,
                     ctypes.POINTER(ctypes.c_void_p))(dev, ctypes.byref(IID_IAudioEndpointVolume), CLSCTX_ALL,
                                                      None, ctypes.byref(vol))  # Activate
        if hr != 0 or not vol:
            return None
        muted = wintypes.BOOL()
        if _method(vol, 15, ctypes.c_long, ctypes.POINTER(wintypes.BOOL))(vol, ctypes.byref(muted)) != 0:  # GetMute
            return None
        return bool(muted.value)
    except Exception:
        return None
    finally:
        _release(vol)
        _release(dev)
        _release(enum)


if __name__ == "__main__":
    print("muted:", is_muted())
