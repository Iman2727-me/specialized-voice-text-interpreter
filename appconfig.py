"""Settings shared by the app, the Settings window and the fix dialog: defaults, config.json, word lists,
and the Windows shortcuts (desktop / start with Windows)."""
import json
import os
import sys
from pathlib import Path

APP_NAME = "Specialized Voice-Text Interpreter"
FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).absolute().parent

DEFAULT_CONFIG = {
    "hotkey": "mouse5",                # Mouse 5 (forward side button). Press to start, press again to stop.
    "mode": "toggle",                  # "toggle" = press to start/stop, "hold" = hold to talk
    "hotkey2": "ctrl+shift+space",     # optional second trigger (set to null to disable)
    "mode2": "hold",
    "suppress_mouse_buttons": True,    # swallow the mouse button so the browser doesn't also go forward/back
    "fix_hotkey": "ctrl+alt+f",        # select text anywhere, press this to correct it and teach the app
    "toggle_hotkey": "ctrl+alt+d",     # turn voice typing on/off
    "cancel_key": "esc",               # while recording: throw the recording away
    "widget": True,                    # small movable sound-wave widget while voice typing is on
    "widget_pos": None,                # [x, y] center of the widget (set by dragging it)
    "start_active": True,              # be ON (listening for the hotkey) as soon as the app starts
    "use_gpu": True,                   # use models/large-v3-turbo on an NVIDIA GPU when it works (scripts/get_gpu.ps1)
    "model": "small.en",               # CPU model: folder under models/
    "device": "cpu",                   # "cpu" (light, works everywhere) or "cuda" (NVIDIA GPU, faster)
    "compute_type": "int8",            # int8 on cpu, float16 on cuda
    "language": "en",
    "beam_size": 3,
    "stream_pause_s": 0.2,             # start transcribing this long after you pause (lower = faster, more CPU)
    "whisper_threads": 0,              # 0 = automatic
    "mic_device": None,                # name fragment or index; null = system default
    "min_seconds": 0.4,                # ignore accidental taps shorter than this
    "max_seconds": 180,
    "normalize_audio": True,           # boost quiet / mumbled speech before recognition
    "vad_threshold": 0.35,             # lower = more sensitive to soft speech (default silero is 0.5)
    "style_prompt": "Okay, so here's the update. I checked it this morning, and it looks good.",
    "remove_fillers": True,            # um, uh, hmm, stutters
    "filler_strong": False,            # also drop "so,", "you know,", "like,", "I mean," (changes your words: off)
    "self_corrections": False,         # "X no wait Y" -> keep only Y (changes your words: off)
    "verbatim": True,                  # keep your exact words: only punctuation, capitals and misheard terms change
    "voice_commands": True,            # "new line", "new paragraph", "scratch that"
    "snap_to_vocab": True,             # fuzzy-correct near-misses to words in vocab.txt
    "word_packs": ["coding"],          # built-in word lists in packs/ (coding & software)
    "snap_threshold": 0.84,
    "llm_enabled": True,               # local Llama cleanup (punctuation, self-corrections, mishearings)
    "llm_min_words": 5,                # shorter dictations skip the LLM (faster, safer)
    "llm_timeout": 10,                 # seconds; on timeout the rule-based text is used
    "llm_threads": 0,                  # 0 = automatic
    "llm_context": 2048,
    "llm_model": None,                 # file name under models/llm/ (null = first .gguf found)
    "paste_method": "clipboard",       # "clipboard" (Ctrl+V, restores your clipboard), "type" (keystrokes) or "none" (log only)
    "end_punctuation": True,           # add a final . or ? when a sentence has none
    "punctuate_pauses": True,          # use where you actually paused to fix commas and periods
    "pause_profile": None,             # your pause lengths (set by "Tune to my voice"): {"none", "comma", "sentence"} seconds
    "voice_tuned": None,               # date of the last "Tune to my voice"
    "about_me": "",                    # a sentence or two about what you usually talk about (helps with context)
    "use_app_context": True,           # tell the cleanup whether you're in email, chat, code or a document
    "trailing_space": True,            # end every dictation with a space so the next one doesn't run into it
    "sounds": False,                   # beeps on start/stop (the widget is the indicator)
    "keep_history": False,             # history.jsonl: every dictation's text, kept on disk (off = nothing is saved)
    "save_training_pairs": False,      # pairs.jsonl: before/after sentences of your fixes (off = only word rules are kept)
    "keep_on_clipboard": True,         # leave the last dictation on the clipboard (in case you weren't in a text box)...
    "clipboard_keep_minutes": 10,      # ...then wipe it from the clipboard and from memory after this long
}

CONFIG_PATH = APP_DIR / "config.json"


def load_config():
    cfg, raw = dict(DEFAULT_CONFIG), {}
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"config.json unreadable ({e}); using defaults")
    else:
        try:
            CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
        except Exception:
            pass
    if "overlay" in raw and "widget" not in raw:
        raw["widget"] = bool(raw["overlay"])  # settings from older versions
    cfg.update(raw)
    return cfg


def save_config(updates):
    """Merge `updates` into config.json (keeps every other setting), written atomically."""
    current = {}
    if CONFIG_PATH.exists():
        try:
            current = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            current = {}
    merged = dict(DEFAULT_CONFIG)
    merged.update(current)
    merged.update(updates)
    for legacy in ("overlay", "overlay_position"):
        merged.pop(legacy, None)
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)
    return merged


VOCAB_HEADER = (
    "# Your words: one per line. Names, jargon, product terms, anything the app should spell your way.\n"
    "# Optional: add what it tends to hear wrong after a pipe, and it will always fix those:\n"
    "#   kubectl | cube control | cube cuddle\n"
    "# Near-misses are also snapped to these automatically. Keep it to your most important terms.\n"
)
REPL_HEADER = (
    "# Fix recurring mistakes. Format:  what it wrote => what you want\n"
    "# Case-insensitive, whole words only. Example:\n"
    "# cube control => kubectl\n"
)
LEARNED_HEADER = "# Auto-learned from your fixes (Fix hotkey). Safe to edit or delete lines.\n"


def read_lines(name, header):
    path = APP_DIR / name
    if not path.exists():
        path.write_text(header, encoding="utf-8")
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def append_lines(name, header, new_lines):
    existing = set(read_lines(name, header))
    fresh = [l for l in new_lines if l not in existing]
    if fresh:
        with open(APP_DIR / name, "a", encoding="utf-8") as f:
            f.write("\n".join(fresh) + "\n")
    return fresh


PACKS_DIR = APP_DIR / "packs"


def available_packs():
    return sorted(p.stem for p in PACKS_DIR.glob("*.txt")) if PACKS_DIR.exists() else []


def read_pack(name):
    """Lines of a built-in word pack (same format as vocab.txt; lines with '=>' are replacements)."""
    path = PACKS_DIR / f"{name}.txt"
    if not path.exists():
        return []
    return [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.strip().startswith("#")]


def add_vocab_aliases(term, aliases):
    """Add 'heard as' spellings to a word in vocab.txt (adds the word if it isn't there). Returns the new ones."""
    path = APP_DIR / "vocab.txt"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else VOCAB_HEADER.splitlines()
    new = []
    for i, line in enumerate(lines):
        if line.strip().startswith("#") or not line.strip():
            continue
        parts = [p.strip() for p in line.split("|")]
        if parts[0] == term:
            have = {p.lower() for p in parts}
            new = [a for a in aliases if a and a.lower() not in have]
            if new:
                lines[i] = " | ".join(parts + new)
            break
    else:
        new = [a for a in aliases if a and a.lower() != term.lower()]
        lines.append(" | ".join([term] + new))
    path.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
    return new


def read_text(name, header=""):
    path = APP_DIR / name
    return path.read_text(encoding="utf-8") if path.exists() else header


def write_text(name, text):
    (APP_DIR / name).write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")


# ---------- Windows shortcuts ----------
def launch_target():
    """(target, arguments) that starts Specialized Voice-Text Interpreter without a console window."""
    if FROZEN:
        return str(Path(sys.executable)), ""
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return str(pyw if pyw.exists() else sys.executable), f'"{APP_DIR / "dictate.py"}"'


def _known_folder(name):
    import ctypes
    from ctypes import wintypes
    csidl = {"desktop": 0x0010, "startup": 0x0007}[name]
    buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    return Path(buf.value)


def _write_shortcut(lnk_path, description):
    """Create a .lnk with PowerShell's WScript.Shell (no extra Python packages needed)."""
    import subprocess
    target, args = launch_target()
    icon = APP_DIR / "app.ico"
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LD_LNK); "
        "$s.TargetPath = $env:LD_TARGET; $s.Arguments = $env:LD_ARGS; $s.WorkingDirectory = $env:LD_DIR; "
        "$s.Description = $env:LD_DESC; if (Test-Path $env:LD_ICON) { $s.IconLocation = $env:LD_ICON }; $s.Save()"
    )
    env = dict(os.environ, LD_LNK=str(lnk_path), LD_TARGET=target, LD_ARGS=args, LD_DIR=str(APP_DIR),
               LD_DESC=description, LD_ICON=str(icon))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env,
                       capture_output=True, text=True, creationflags=0x08000000)
    if r.returncode != 0 or not Path(lnk_path).exists():
        raise RuntimeError(r.stderr.strip() or "could not create shortcut")
    return Path(lnk_path)


def desktop_shortcut_path():
    return _known_folder("desktop") / "Specialized Voice-Text Interpreter.lnk"


def create_desktop_shortcut():
    return _write_shortcut(desktop_shortcut_path(), "Specialized Voice-Text Interpreter - private voice typing")


def startup_shortcut_path():
    return _known_folder("startup") / "Specialized Voice-Text Interpreter.lnk"


def start_with_windows_enabled():
    return startup_shortcut_path().exists()


def set_start_with_windows(on):
    p = startup_shortcut_path()
    if on:
        _write_shortcut(p, "Start Specialized Voice-Text Interpreter when you sign in")
    elif p.exists():
        p.unlink()
